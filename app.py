import os
import asyncio, threading
import base64
import json
import uuid
import pyaudio
import numpy as np
import time
from aws_sdk_bedrock_runtime.client import BedrockRuntimeClient, InvokeModelWithBidirectionalStreamOperationInput
from aws_sdk_bedrock_runtime.models import InvokeModelWithBidirectionalStreamInputChunk, BidirectionalInputPayloadPart
from aws_sdk_bedrock_runtime.config import Config, HTTPAuthSchemeResolver, SigV4AuthScheme
from smithy_aws_core.credentials_resolvers.environment import EnvironmentCredentialsResolver


from flask import Flask, render_template, request, jsonify
from flask_sock import Sock

app = Flask(__name__)
sock = Sock(app)
clients = set()
user_clicked_event = asyncio.Event()

background_loop = asyncio.new_event_loop()

def run_background_loop(loop):
    asyncio.set_event_loop(loop)
    loop.run_forever()

threading.Thread(target=run_background_loop, args=(background_loop,), daemon=True).start()


print("Registered routes:")
for rule in app.url_map.iter_rules():
    print(rule)


# Audio configuration
INPUT_SAMPLE_RATE = 16000
OUTPUT_SAMPLE_RATE = 24000
CHANNELS = 1
FORMAT = pyaudio.paInt16
CHUNK_SIZE = 1024

@app.route("/")
def index():
    return render_template("index.html")

#####
class SimpleNovaSonic:
    def __init__(self, model_id='amazon.nova-sonic-v1:0', region='us-east-1'):
        self.model_id = model_id
        self.region = region
        self.client = None
        self.stream = None
        self.response = None
        self.is_active = False
        self.prompt_name = str(uuid.uuid4())
        self.content_name = str(uuid.uuid4())
        self.audio_content_name = str(uuid.uuid4())
        self.audio_queue = asyncio.Queue()
        self.role = None
        self.display_assistant_text = False
        
    def _initialize_client(self):
        """Initialize the Bedrock client."""
        config = Config(
            endpoint_uri=f"https://bedrock-runtime.{self.region}.amazonaws.com",
            region=self.region,
            aws_credentials_identity_resolver=EnvironmentCredentialsResolver(),
            http_auth_scheme_resolver=HTTPAuthSchemeResolver(),
            http_auth_schemes={"aws.auth#sigv4": SigV4AuthScheme()}
        )
        self.client = BedrockRuntimeClient(config=config)
    
    async def send_event(self, event_json):
        """Send an event to the stream."""
        event = InvokeModelWithBidirectionalStreamInputChunk(
            value=BidirectionalInputPayloadPart(bytes_=event_json.encode('utf-8'))
        )
        await self.stream.input_stream.send(event)
    
    async def start_session(self, speech_prompt):
        """Start a new session with Nova Sonic."""
        print("initializing Nova client...")
        if not self.client:
            self._initialize_client()
            
        # Initialize the stream
        self.stream = await self.client.invoke_model_with_bidirectional_stream(
            InvokeModelWithBidirectionalStreamOperationInput(model_id=self.model_id)
        )
        self.is_active = True
        
        # Send session start event
        session_start = '''
        {
          "event": {
            "sessionStart": {
              "inferenceConfiguration": {
                "maxTokens": 1024,
                "topP": 0.9,
                "temperature": 0.7
              }
            }
          }
        }
        '''
        await self.send_event(session_start)
        
        # Send prompt start event
        prompt_start = f'''
        {{
          "event": {{
            "promptStart": {{
              "promptName": "{self.prompt_name}",
              "textOutputConfiguration": {{
                "mediaType": "text/plain"
              }},
              "audioOutputConfiguration": {{
                "mediaType": "audio/lpcm",
                "sampleRateHertz": 24000,
                "sampleSizeBits": 16,
                "channelCount": 1,
                "voiceId": "matthew",
                "encoding": "base64",
                "audioType": "SPEECH"
              }}
            }}
          }}
        }}
        '''
        await self.send_event(prompt_start)
        
        # Send system prompt
        text_content_start = f'''
        {{
            "event": {{
                "contentStart": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.content_name}",
                    "type": "TEXT",
                    "interactive": true,
                    "role": "SYSTEM",
                    "textInputConfiguration": {{
                        "mediaType": "text/plain"
                    }}
                }}
            }}
        }}
        '''
        await self.send_event(text_content_start)
        
        # system_prompt = "You are a friendly assistant. The user and you will engage in a spoken dialog " \
        #     "exchanging the transcripts of a natural real-time conversation. Keep your responses short, " \
        #     "generally two or three sentences for chatty scenarios."
        #system_prompt = "You are a technical interviewer. Your expertise is in Java programming. The user would be a candidate for a senior developer position. The user and you will engage in a live interview where you would ask Java related questions. Exchange the transcripts like a natural real-time conversation. When the user asks to end the interview provide him the feedback."
        system_prompt = speech_prompt

        text_input = f'''
        {{
            "event": {{
                "textInput": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.content_name}",
                    "content": "{system_prompt}"
                }}
            }}
        }}
        '''
        await self.send_event(text_input)
        
        text_content_end = f'''
        {{
            "event": {{
                "contentEnd": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.content_name}"
                }}
            }}
        }}
        '''
        await self.send_event(text_content_end)
        
        # Start processing responses
        print("Start processing responses....")
        self.response = asyncio.create_task(self._process_responses())
    
    async def start_audio_input(self):
        """Start audio input stream."""
        audio_content_start = f'''
        {{
            "event": {{
                "contentStart": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.audio_content_name}",
                    "type": "AUDIO",
                    "interactive": true,
                    "role": "USER",
                    "audioInputConfiguration": {{
                        "mediaType": "audio/lpcm",
                        "sampleRateHertz": 16000,
                        "sampleSizeBits": 16,
                        "channelCount": 1,
                        "audioType": "SPEECH",
                        "encoding": "base64"
                    }}
                }}
            }}
        }}
        '''
        await self.send_event(audio_content_start)
    
    async def send_audio_chunk(self, audio_bytes):
        """Send an audio chunk to the stream."""
        if not self.is_active:
            return
            
        blob = base64.b64encode(audio_bytes)
        audio_event = f'''
        {{
            "event": {{
                "audioInput": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.audio_content_name}",
                    "content": "{blob.decode('utf-8')}"
                }}
            }}
        }}
        '''
        await self.send_event(audio_event)
    
    async def end_audio_input(self):
        """End audio input stream."""
        audio_content_end = f'''
        {{
            "event": {{
                "contentEnd": {{
                    "promptName": "{self.prompt_name}",
                    "contentName": "{self.audio_content_name}"
                }}
            }}
        }}
        '''
        await self.send_event(audio_content_end)
    
    async def end_session(self):
        """End the session."""
        if not self.is_active:
            return
            
        prompt_end = f'''
        {{
            "event": {{
                "promptEnd": {{
                    "promptName": "{self.prompt_name}"
                }}
            }}
        }}
        '''
        await self.send_event(prompt_end)
        
        session_end = '''
        {
            "event": {
                "sessionEnd": {}
            }
        }
        '''
        await self.send_event(session_end)
        # close the stream
        await self.stream.input_stream.close()
    
    async def _process_responses(self):
        """Process responses from the stream."""
        try:
            print("inside process response is_active=", self.is_active)
            while self.is_active:
                output = await self.stream.await_output()
                result = await output[1].receive()
                
                if result.value and result.value.bytes_:
                    response_data = result.value.bytes_.decode('utf-8')
                    json_data = json.loads(response_data)
                    
                    if 'event' in json_data:
                        # Handle content start event
                        if 'contentStart' in json_data['event']:
                            content_start = json_data['event']['contentStart'] 
                            # set role
                            self.role = content_start['role']
                            # Check for speculative content
                            if 'additionalModelFields' in content_start:
                                additional_fields = json.loads(content_start['additionalModelFields'])
                                if additional_fields.get('generationStage') == 'SPECULATIVE':
                                    self.display_assistant_text = True
                                else:
                                    self.display_assistant_text = False
                                
                        # Handle text output event
                        elif 'textOutput' in json_data['event']:
                            text = json_data['event']['textOutput']['content']    
                           
                            if (self.role == "ASSISTANT" and self.display_assistant_text):
                                print(f"Assistant: {text}")
                                broadcast_transcript("Assistant", text)
                            elif self.role == "USER":
                                print("printing user text")
                                print(f"User: {text}")
                                broadcast_transcript("user", text)
                        
                        # Handle audio output
                        elif 'audioOutput' in json_data['event']:
                            #time.sleep(0.001)
                            audio_content = json_data['event']['audioOutput']['content']
                            #print('audio content start .......')
                            # print(audio_content)
                            # print('audio content end .........')
                            audio_bytes = base64.b64decode(audio_content)
                            payload = push_model_audio_chunk(audio_bytes)
                            broadcast_audio("Assistant", payload)
                            #print('audio content end .........')
                            await self.audio_queue.put(audio_bytes)
        except Exception as e:
            print(f"Error processing responses: {e}")
    
    async def play_audio(self):
        """Play audio responses."""
        p = pyaudio.PyAudio()
        stream = p.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=OUTPUT_SAMPLE_RATE,
            output=True,
            #output_device_index=3
        )
        p.get_device_info_by_index(3)
        
        try:
            while self.is_active:
                audio_data = await self.audio_queue.get()
                stream.write(audio_data)
        except Exception as e:
            print(f"Error playing audio: {e}")
        finally:
            stream.stop_stream()
            stream.close()
            p.terminate()
            print("Audio playing stopped.")

    async def capture_audio(self):
        """Capture audio from microphone and send to Nova Sonic."""
        p = pyaudio.PyAudio()
        stream = p.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=INPUT_SAMPLE_RATE,
            input=True,
            frames_per_buffer=CHUNK_SIZE,
            #input_device_index=1
        )
        #p.get_device_info_by_index(1)
        print("Starting audio capture. Speak into your microphone...")
        #print("Press Enter to stop...")
        
        await self.start_audio_input()
        
        try:
            while self.is_active:
                #print("is_active = ", self.is_active)
                audio_data = stream.read(CHUNK_SIZE, exception_on_overflow=False)
                #print("audio_data = ", audio_data)
                await self.send_audio_chunk(audio_data)
                await asyncio.sleep(0.01)
            print("exit while loop..")
        except Exception as e:
            print(f"Error capturing audio: {e}")
        finally:
            #print("in finally is_active = ", self.is_active)
            #print("user_clicked_event value=", user_clicked_event.is_set())
            stream.stop_stream()
            stream.close()
            p.terminate()
            print("Audio capture stopped.")
            await self.end_audio_input()
#####

#####

@sock.route('/transcripts')
def transcripts(ws):
    #print("is this the websocket???")
    #print(ws)
    clients.add(ws)
    try:
        while True:
            msg = ws.receive()  # Not expecting messages from UI
            if msg is None:
                break
    finally:
        clients.remove(ws)

def push_model_audio_chunk(f32_pcm_array_or_bytes, sample_rate: int = 16000):
    """
    Push a model audio chunk (float32 PCM) to the UI via WebSocket broadcast.

    Args:
        f32_pcm_array_or_bytes: Float32 numpy array (mono) or raw bytes.
        sample_rate: Sample rate in Hz, default 16000.
    """

    # ✅ Convert to bytes if it's a NumPy array
    if isinstance(f32_pcm_array_or_bytes, np.ndarray):
        # Ensure float32 type
        if f32_pcm_array_or_bytes.dtype != np.float32:
            f32_pcm_array_or_bytes = f32_pcm_array_or_bytes.astype(np.float32)
        audio_bytes = f32_pcm_array_or_bytes.tobytes()
    else:
        audio_bytes = f32_pcm_array_or_bytes

    # ✅ Base64 encode for WebSocket transport
    payload = {
        "type": "audio",
        "sampleRate": sample_rate,
        "audioChunk": base64.b64encode(audio_bytes).decode("utf-8"),
        #"data": audio_bytes.decode("utf-8"),
    }

    return payload

def broadcast_transcript(role, text):
    """Send a transcript line to all connected UIs."""
    #print("in broadcast........")
    #print(role)
    #print(text)
    dead_clients = []
    for ws in clients:
        try:
            #print("sending transcriot to websocket")
            transcript_data = {"role": role, "text": text}
            ws.send(json.dumps(transcript_data))
            #ws.send_json({"role": role, "text": text})
        except Exception as e:
            print(f"An error occurred: {e}")
            dead_clients.append(ws)
    for ws in dead_clients:
        #print("killing socket")
        clients.remove(ws)

def broadcast_audio(role, payload):
    """Send a transcript line to all connected UIs."""
    #
    # print("in broadcast audio........")
    #print(role)
    #print(payload)
    dead_clients = []
    for ws in clients:
        try:
            #print("sending audio to websocket")
            #transcript_data = {"role": role, "text": text}
            ws.send(json.dumps(payload))
            #ws.send_json({"role": role, "text": text})
        except Exception as e:
            print(f"An error occurred in audio broadcast: {e}")
            dead_clients.append(ws)
    for ws in dead_clients:
        #print("killing socket")
        clients.remove(ws)
#####

async def main1(speech_prompt):
    print("inside main1 ........")
    # Create Nova Sonic client
    nova_client = SimpleNovaSonic()
    
    # Start session
    await nova_client.start_session(speech_prompt=speech_prompt)
    
    # Start audio playback task
    # playback_task = asyncio.create_task(nova_client.play_audio())
    
    # Start audio capture task
    capture_task = asyncio.create_task(nova_client.capture_audio())
    
    print("Waiting for user click...")
    if user_clicked_event.is_set():
        print("user_clicked_event is set. Clearing it....")
        user_clicked_event.clear()
    await user_clicked_event.wait()  # ⏳ blocks until set()
    print("User clicked! Continuing execution...")
        
    # First cancel the tasks
    tasks = []
    # if not playback_task.done():
    #     tasks.append(playback_task)
    if not capture_task.done():
        tasks.append(capture_task)
    for task in tasks:
        if not task.cancelled():
            print("cancelling task 2:: ", task)
            task.cancel()
    if tasks:
        print("remaining tasks:: ", tasks)
        await asyncio.gather(*tasks, return_exceptions=True)
    
    # End session
    await nova_client.end_session()
    nova_client.stream.close()
    nova_client.is_active = False

    # cancel the response task
    if nova_client.response and not nova_client.response.done():
        nova_client.response.cancel()

    print("Session closed")

@app.route("/api/start_interview", methods=["POST"])
def start_interview():

    user_clicked_event.clear()

    os.environ['AWS_ACCESS_KEY_ID'] = ""
    os.environ['AWS_SECRET_ACCESS_KEY'] = ""
    os.environ['AWS_DEFAULT_REGION'] = ""

    data = request.get_json()
    subject = data.get("subject")
    level = data.get("level")
    topics = data.get("topics", "")
    end_cue = data.get("endCue", "stop")

    speech_prompt = f"""
    You are an interviewer conducting a {level}-level interview on {subject}.\
    Ask technical and scenario-based questions.\
    Cover topics: {topics if topics else 'core concepts of ' + subject}.\
    Stop when the user says '{end_cue}'.\
    Keep tone professional and concise.\
    """.strip()

    print(f"Generated prompt: {speech_prompt}")

    #asyncio.run(main1(speech_prompt=speech_prompt))
    # 🚀 Run async function on background loop
    future = asyncio.run_coroutine_threadsafe(main1(speech_prompt=speech_prompt), background_loop)

    return jsonify({"status": "interview started", "prompt": speech_prompt})


@app.route("/api/stop_interview", methods=["POST"])
def stop_interview():
    print("Interview stopped.")

    user_clicked_event.set()  # ✅ unblocks whoever is waiting
    
    return jsonify({"status": "stopped"})


if __name__ == "__main__":
    app.run(debug=True, port=8000)
