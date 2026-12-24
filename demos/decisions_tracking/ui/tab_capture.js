const tabOption = document.querySelector("#captureTab");
const tabNotice = document.querySelector("#tabNotice");
const tabDetail = document.createElement("span");
const checkTab = document.createElement("button");
const tabMime = ["video/mp4;codecs=avc3", "video/mp4;codecs=avc1", "video/mp4"].find(type =>
  window.MediaRecorder?.isTypeSupported(type));
let handle, capture;

function setupTabCapture() {
  if (tabMime && navigator.mediaDevices?.setCaptureHandleConfig &&
      navigator.mediaDevices.getDisplayMedia && window.MediaStreamTrack?.prototype.getCaptureHandle) {
    try {
      const id = crypto.randomUUID();
      navigator.mediaDevices.setCaptureHandleConfig({handle:id, permittedOrigins:[location.origin]});
      handle = id;
      tabOption.checked = true;
      checkTab.textContent = "Check recording";
      checkTab.style.cssText = "padding:3px 9px;font-size:14px;margin-right:10px";
      checkTab.onclick = checkRecording;
      tabNotice.before(checkTab);
      tabNotice.after(tabDetail);
      return;
    } catch {}
  }
  tabNotice.textContent = "Camera only. Use desktop Chrome for tab recording.";
}

async function checkRecording() {
  if (tabOption.disabled || checkTab.disabled) return;
  checkTab.disabled = true;
  document.querySelector("#start").inert = true;
  tabNotice.textContent = "Check only. Share this tab to test recording without motion.";
  let source;
  try {
    source = await selectTab();
    const {recorder} = source;
    const parts = [];
    const done = new Promise((resolve, reject) => {
      recorder.ondataavailable = event => parts.push(event.data);
      recorder.onstop = resolve;
      recorder.onerror = event => reject(event.error);
    });
    recorder.start();
    setTimeout(() => { if (recorder.state === "recording") recorder.stop() }, 1200);
    await done;
    const clip = new Blob(parts);
    if (await clip.slice(4,8).text() !== "ftyp" || !(await clip.text()).includes("mdat")) {
      throw Error("Encoder produced no MP4 frames.");
    }
    tabNotice.textContent = "Recording check passed. Press Start and share this tab again to track.";
  } catch (error) {
    tabNotice.textContent = "Recording check failed.";
    if (!tabDetail.textContent) tabDetail.textContent = " MP4: " + error.message;
  } finally {
    source?.track.stop();
    document.querySelector("#start").inert = false;
    checkTab.disabled = false;
  }
}

async function selectTab() {
  let stream, stage = "Sharing";
  tabDetail.textContent = "";
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video:true, audio:false, selfBrowserSurface:"include", surfaceSwitching:"exclude"
    });
    stage = "Tab verification";
    const [track] = stream.getVideoTracks();
    if (track?.getSettings().displaySurface !== "browser") {
      throw Error("Select Pan tracking · Joshua under Chrome Tab.");
    }
    let cropped = false;
    const matches = () => track.readyState === "live" &&
      (cropped || track.getCaptureHandle()?.handle === handle);
    if (!matches() && !track.getCaptureHandle()?.handle && track.cropTo && window.CropTarget) {
      await track.cropTo(await CropTarget.fromElement(document.documentElement));
      cropped = true;
    }
    if (!matches()) throw Error("Choose this exact Joshua tab.");
    stage = "MP4 setup";
    const recorder = new MediaRecorder(stream, {
      mimeType:tabMime, videoBitsPerSecond:4500000, videoKeyFrameIntervalDuration:2000
    });
    return {recorder, track, matches};
  } catch (error) {
    stream?.getTracks().forEach(t => t.stop());
    tabDetail.textContent = " " + stage + " (" + error.name + "): " + error.message;
    throw error;
  }
}

function finishTab() {
  if (!capture) return;
  const {recorder, track, socket} = capture;
  if (recorder.state !== "inactive") recorder.stop();
  else if (socket.readyState === WebSocket.CONNECTING) socket.close();
  track.stop();
}

function recordTab(source, ticket, runId) {
  const {recorder, track, matches} = source;
  const socket = new WebSocket("ws://" + location.host + "/tab-video/" + ticket);
  capture = {recorder, track, socket, runId};
  let saved = false;
  const cancel = () => {
    track.stop();
    socket.close();
  };
  socket.onopen = () => {
    if (!matches()) return cancel();
    try {
      recorder.start(1000);
      tabNotice.textContent = tabMime.endsWith("avc3") ? "● Tab recording" :
        "● Tab recording · Keep the window size fixed with this encoder.";
    } catch {
      cancel();
    }
  };
  track.oncapturehandlechange = () => {
    if (track.readyState === "live" && !matches()) cancel();
  };
  track.onended = () => { if (capture?.socket === socket) finishTab() };
  recorder.onerror = cancel;
  recorder.ondataavailable = event => {
    if (socket.readyState !== WebSocket.OPEN || !event.data.size) return;
    if (socket.bufferedAmount + event.data.size > 16 * 1024 * 1024) return cancel();
    socket.send(event.data);
  };
  recorder.onstop = () => {
    track.stop();
    if (socket.readyState === WebSocket.OPEN) {
      tabNotice.textContent = "Saving tab…";
      socket.send("finish");
    }
  };
  socket.onmessage = event => {
    if (event.data === "stop" && capture?.socket === socket) finishTab();
    if (event.data === "saved") saved = true;
  };
  socket.onclose = () => {
    track.stop();
    if (capture?.socket !== socket) return;
    capture = null;
    tabNotice.textContent = saved ? "Tab saved" : "Tab recording failed. Check the camera clip.";
    renderRun();
  };
}
