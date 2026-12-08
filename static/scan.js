// Sends camera frames to the server until a clinic ID QR code is found.
const video = document.getElementById("video");
const start = document.getElementById("start");
const state = document.getElementById("state");
const csrf = document.querySelector("#decode-csrf").value;
let stream = null, busy = false, timer = null;

function stop(message) {
  clearInterval(timer);
  if (stream) stream.getTracks().forEach(t => t.stop());
  stream = null;
  video.hidden = true;
  start.textContent = "Start camera";
  state.textContent = message || "";
}

async function sendFrame() {
  if (busy || !stream || !video.videoWidth) return;
  busy = true;
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0);
  canvas.toBlob(async blob => {
    try {
      const body = new FormData();
      body.append("csrf", csrf);
      body.append("frame", blob, "frame.jpg");
      const resp = await fetch("/scan/decode", { method: "POST", body });
      if (!resp.ok || resp.redirected) return stop("Session ended. Reload the page and sign in.");
      const data = await resp.json();
      if (data.url) { stop("Found. Opening record…"); location.assign(data.url); }
      else if (data.error) state.textContent = data.error;
    } catch (e) {
      state.textContent = "Cannot reach the server.";
    } finally {
      busy = false;
    }
  }, "image/jpeg", 0.85);
}

start.addEventListener("click", async () => {
  if (stream) return stop();
  if (!navigator.mediaDevices) {
    return stop("The camera needs https:// or http://127.0.0.1. Use the photo or typing option.");
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
  } catch (e) {
    return stop("Camera not available or permission denied.");
  }
  video.srcObject = stream;
  video.hidden = false;
  await video.play();
  start.textContent = "Stop camera";
  state.textContent = "Hold the QR code in front of the camera.";
  timer = setInterval(sendFrame, 700);
});
