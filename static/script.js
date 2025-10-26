document.addEventListener("DOMContentLoaded", () => {
  const startBtn = document.getElementById("startBtn");
  const stopBtn = document.getElementById("stopBtn");
  const statusDiv = document.getElementById("status");
  const promptBox = document.getElementById("promptBox");

  startBtn.addEventListener("click", async () => {
    const subject = document.getElementById("subject").value.trim();
    const level = document.getElementById("level").value;
    const topics = document.getElementById("topics").value.trim();
    const endCue = document.getElementById("endCue").value.trim();

    if (!subject) {
      alert("Please enter a subject!");
      return;
    }

    //statusDiv.textContent = "🎤 Starting interview...";
    statusDiv.textContent = "🎤 Interview started. Listening...";
    startBtn.disabled = true;
    stopBtn.disabled = false;

    try {
      const response = await fetch("/api/start_interview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subject, level, topics, endCue })
      });

      const result = await response.json();
      promptBox.textContent = "Prompt:\n" + result.prompt;
      statusDiv.textContent = "🎤 Interview started. Listening...";
    } catch (err) {
      console.error(err);
      statusDiv.textContent = "❌ Error starting interview.";
      startBtn.disabled = false;
      stopBtn.disabled = true;
    }
  });

  stopBtn.addEventListener("click", async () => {
    try {
      await fetch("/api/stop_interview", { method: "POST" });
      statusDiv.textContent = "🛑 Interview stopped.";
    } catch (err) {
      console.error(err);
      statusDiv.textContent = "❌ Error stopping interview.";
    } finally {
      startBtn.disabled = false;
      stopBtn.disabled = true;
    }
  });
});
