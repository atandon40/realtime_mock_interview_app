//import * as THREE from "https://unpkg.com/three@0.165.0/build/three.module.js";
//import { GLTFLoader } from "https://unpkg.com/three@0.165.0/examples/jsm/loaders/GLTFLoader.js?module";
//import * as THREE from "../libs/three.module.js";
//import { GLTFLoader } from "../libs/GLTFLoader.js";
//import { CTHREE } from '../../templates/';

document.addEventListener("DOMContentLoaded", () => {
  console.log("console....")
  const container = document.getElementById("avatar-container");
  const CTHREE = window.App.CTHREE;
  const CGLTFLoader = window.App.CGLTFLoader;
  const startBtn = document.getElementById("startBtn");
  const stopBtn = document.getElementById("stopBtn");
  const statusDiv = document.getElementById("status");
  const promptBox = document.getElementById("promptBox");

  let scene, camera, renderer, avatar, jawBone, dataArray;
  const sampleRate = 24000;
  const audioContext = new AudioContext({ sampleRate });
  let playhead = audioContext.currentTime; 
  const analyser = audioContext.createAnalyser();
  let lastChunkTime = 0;
  let isPlayingTTS = false;
  let mouth = null; 
  let headMesh = null;
  let mouthValue = 0;
  let mouthOpenValue = 0;
  let smileValue = 0;
  let ws;

  startBtn.addEventListener("click", async () => {
    openWebsocket();
    startAudioStream(ws);
    await initMic();
    const subject = document.getElementById("subject").value.trim();
    const level = document.getElementById("level").value;
    const topics = document.getElementById("topics").value.trim();
    const endCue = document.getElementById("endCue").value.trim();

    if (!subject) {
      alert("Please enter a subject!");
      return;
    }

    statusDiv.textContent = "🎤 Starting interview...";
    //statusDiv.textContent = "🎤 Interview started. Listening...";
    startBtn.disabled = true;
    stopBtn.disabled = false;

    try {
      const response = await fetch("/api/start_interview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subject, level, topics, endCue })
      });

      const result = await response.json();
      //promptBox.textContent = "Your interview has ended.\n Thank you for using Mock Interview Assistant.\n We are glad to help you prepare!";
      promptBox.textContent = "Welcome to Mock Interview Assistant.\n Your " + level + " level interview on " + subject + " has started.\n Please speak to begin."
      //promptBox.textContent = "Prompt:\n" + result.prompt;
      statusDiv.textContent = "🎤 Interview started. Listening 11...";
    } catch (err) {
      console.error(err);
      statusDiv.textContent = "❌ Error starting interview.";
      startBtn.disabled = false;
      stopBtn.disabled = true;
    }
  });

  stopBtn.addEventListener("click", async () => {
    try {
      await endMic();

      await fetch("/api/stop_interview", { method: "POST" });
      statusDiv.textContent = "🛑 Interview stopped.";
      promptBox.textContent = "Your interview has ended.\n Thank you for using Mock Interview Assistant.\n We are glad to help you prepare!";
    } catch (err) {
      console.error(err);
      statusDiv.textContent = "❌ Error stopping interview.";
    } finally {
      startBtn.disabled = false;
      stopBtn.disabled = true;
    }

    closeWebSocket();
    container.removeChild(renderer.domElement);
  });

  function openWebsocket(){
    ws = new WebSocket(`ws://${location.host}/transcripts`);
        ws.onopen = () => {
        console.log("✅ Connected to WebSocket server");
        };

        ws.onerror = (err) => {
            console.error("❌ WebSocket error:", err.msg);
        };

        ws.onclose = () => {
            console.log("⚠️ WebSocket closed");
        };
  }

  function closeWebSocket(){
    if (ws.readyState === WebSocket.OPEN) {
      ws.close(1000, 'Normal Closure'); // Example with code and reason
    } else {
      console.warn('WebSocket is not open, cannot close gracefully.');
    }
  }
  

  let micStream = null;
  let micEnabled = true;
  let isPlaybackActive = false;   // New flag
  let playbackTimeout = null;
  let reenableTimeout = null;
  
  function disableMic() {
    console.log('Disabling mic micEnabled', micEnabled);
    console.log('Disabling mic micStream', micStream);
    if (!micStream || !micEnabled) return;
    micStream.getTracks().forEach(track => (track.enabled = false));
    micEnabled = false;
    console.log("🎙️ Microphone disabled during playback");
  }

function enableMic() {
    if (!micStream || micEnabled) return;
    micStream.getTracks().forEach(track => (track.enabled = true));
    micEnabled = true;
    console.log("🎙️ Microphone re-enabled after playback");
  }

async function initMic() {
  if (micStream) {
    console.log('micStream already exists. Killing it.')
    micStream.getTracks().forEach(track => track.stop());
  }
  console.log('micStream', micStream)
  micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  console.log("🎙️ Microphone ready");
} 

async function endMic() {
  if (micStream) {
    console.log('micStream exists. Killing it.')
    micStream.getTracks().forEach(track => track.stop());
  }
  micStream = null;
  console.log('micStream ended', micStream)
} 

  function base64ToFloat32Array(base64) {
      // 1️⃣ Decode base64 → binary string
      const binary = atob(base64);

      // 2️⃣ Convert binary → bytes
      const len = binary.length;
      const buffer = new ArrayBuffer(len);
      const bytes = new Uint8Array(buffer);
      for (let i = 0; i < len; i++) {
        bytes[i] = binary.charCodeAt(i);
      }
          // 3️⃣ Interpret as 16-bit signed integers
        const int16View = new Int16Array(buffer);

        // 4️⃣ Convert Int16 PCM (-32768..32767) → Float32 (-1..1)
        const float32 = new Float32Array(int16View.length);
        for (let i = 0; i < int16View.length; i++) {
          float32[i] = int16View[i] / 32768.0;
        }

        return float32;
      }

  function resetPlayhead() {
      playhead = audioContext.currentTime;
  }

  function playAudioChunkAuto(base64Chunk) {
        const now = performance.now();
        if (now - lastChunkTime > 1000) resetPlayhead();
        lastChunkTime = now;
        playAudioChunk(base64Chunk);
  }

  async function playAudioChunk(base64Chunk) {
      const floatArray = base64ToFloat32Array(base64Chunk);
      if (floatArray.length === 0) return;

      // Mark playback as active and disable mic once
      if (!isPlaybackActive) {
        isPlaybackActive = true;
        disableMic();
      }

      const buffer = audioContext.createBuffer(1, floatArray.length, audioContext.sampleRate);
      buffer.copyToChannel(floatArray, 0);
      const source = audioContext.createBufferSource();
      source.buffer = buffer;
      analyser.fftSize = 4096;
      source.connect(analyser);
      source.connect(audioContext.destination);

      // Keep playhead aligned
      // if (audioContext.currentTime > playhead - 0.1) {
      //   playhead = audioContext.currentTime;
      // }

      // Schedule start so chunks play back-to-back
      source.start(playhead);
      playhead += buffer.duration;

      // Cancel any previous "re-enable mic" timer
      if (reenableTimeout) clearTimeout(reenableTimeout);
        // Each time we get a chunk, reset the “silence timeout”
      // so mic only re-enables after all chunks are done
      // Schedule mic re-enable *after the last chunk finishes*
      const delay = (playhead - audioContext.currentTime) * 1000 + 200; // +200ms buffer
      reenableTimeout = setTimeout(() => {
        console.log("🎧 All LLM audio finished — re-enabling mic");
        isPlaybackActive = false;
        enableMic();
      }, delay);
    }

  function animate() {
    requestAnimationFrame(animate);
    //console.log("this is analyser 22...")
     //console.log(analyser)
     //console.log(headMesh)
      if (analyser && headMesh) {
        //console.log("this is analyser 22...")
        const dataArray = new Uint8Array(analyser.frequencyBinCount);
        analyser.getByteFrequencyData(dataArray);

        // Compute RMS and centroid
        let sumSquares = 0, weightedSum = 0, total = 0;
        for (let i = 0; i < dataArray.length; i++) {
          const val = dataArray[i] / 255.0;
          sumSquares += val * val;
          weightedSum += val * i;
          total += val;
        }
        const rms = Math.sqrt(sumSquares / dataArray.length);
        const centroid = total > 0 ? weightedSum / total : 0;
        const normalizedCentroid = centroid / dataArray.length;

        // Smooth amplitude
        const amplitude = Math.pow(rms * 4.0, 0.4);
        const targetMouth = Math.min(amplitude, 0.3);
        mouthOpenValue += (targetMouth - mouthOpenValue) * 0.25;

        const infl = headMesh.morphTargetInfluences;
        const dict = headMesh.morphTargetDictionary;
        for (let k in dict) infl[dict[k]] = 0;

        if (mouthOpenValue < 0.25) {
          // Fully closed mouth during silence
          infl[dict["viseme_PP"]] = 0.8;
          //infl[dict["mouthClose"]] = 0.2;
          infl[dict["viseme_sil"]] = 0.6;
        } else {
          // === Main speech mouth ===
          infl[dict["jawOpen"]] = mouthOpenValue * 0.6;
          infl[dict["mouthOpen"]] = mouthOpenValue * 0.4;
          infl[dict["viseme_aa"]] = mouthOpenValue * 0.7;

          // Vowel shaping based on frequency
          if (normalizedCentroid < 0.25) {
            infl[dict["viseme_U"]] = mouthOpenValue * 0.5;
            infl[dict["viseme_O"]] = mouthOpenValue * 0.5;
          } else if (normalizedCentroid < 0.55) {
            infl[dict["viseme_aa"]] = mouthOpenValue * 0.7;
            infl[dict["viseme_E"]] = mouthOpenValue * 0.4;
          } else {
            infl[dict["viseme_I"]] = mouthOpenValue * 0.5;
            infl[dict["viseme_E"]] = mouthOpenValue * 0.5;
          }

          // Random quick closures for "M", "B", "P" (simulated bursts)
          if (mouthOpenValue > 0.1 && mouthOpenValue < 0.2 && Math.random() < 0.15) {
            infl[dict["viseme_PP"]] = 0.6;
            infl[dict["mouthClose"]] = 0.5;
          }

          // Occasional F/V rounding
          if (normalizedCentroid > 0.6 && Math.random() < 0.05) {
            infl[dict["viseme_FF"]] = 0.4;
          }
        }
      }
    renderer.render(scene, camera);
  }  

  async function initScene() {
    scene = new CTHREE.Scene();

    camera = new CTHREE.PerspectiveCamera(35, container.clientWidth / container.clientHeight, 0.1, 1000);
    camera.position.set(0, 15.2, 4.5);

    renderer = new CTHREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.setPixelRatio(window.devicePixelRatio);
    container.appendChild(renderer.domElement);

    const light = new CTHREE.DirectionalLight(0xffffff, 1);
    light.position.set(1, 1, 2);
    scene.add(light);
    scene.add(new CTHREE.AmbientLight(0xffffff, 0.6));

    const loader = new CGLTFLoader();
    loader.load("https://models.readyplayer.me/68edcfb6f840c2446206244e.glb?morphTargets=ARKit,Oculus Visemes,mouthOpen,mouthSmile", (gltf) => {
      avatar = gltf.scene;
      avatar.scale.set(8.8, 8.8, 8.8);
      scene.add(avatar);

      avatar.traverse((child) => {
          if (child.name === "Wolf3D_Head") {
            headMesh = child;
          }
        });

      animate();
    });
  }

  async function startAudioStream(ws) {
      await initScene();
        ws.onmessage = (event) => {
            const msg = JSON.parse(event.data);
            if (msg.audioChunk) {
              playAudioChunkAuto(msg.audioChunk);
            }
            if (msg.role && msg.text) {
                //console.log('message has transcript.....')
                //document.getElementById('transcripts').innerHTML += `<p><b>${msg.role}:</b> ${msg.text}</p>`;
            }
        };
    }

//startAudioStream(ws);




});
