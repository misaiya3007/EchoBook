const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];

const state = {
  file: null,
  job: null,
  result: null,
  engineReady: false,
  pollToken: 0,
  source: "accompaniment",
  lyricOffset: 0,
  activeLyric: -1,
  apiBase: location.protocol === "file:" ? "http://127.0.0.1:4173" : ""
};

const audio = $("#audioPlayer");
const apiUrl = path => `${state.apiBase}${path}`;
const formatTime = seconds => `${Math.floor((seconds || 0) / 60)}:${String(Math.floor((seconds || 0) % 60)).padStart(2, "0")}`;

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove("show"), 2800);
}

function setView(name) {
  $("#setupView").hidden = name !== "setup";
  $("#processView").hidden = name !== "process";
  $("#playerView").hidden = name !== "player";
  document.body.dataset.view = name;
}

function guessMetadata(fileName) {
  const stem = fileName.replace(/\.[^/.]+$/, "").replace(/[（(【\[].*?(?:[）)】\]])/g, "").trim();
  const parts = stem.split(/\s+[-—–]\s+/).map(part => part.trim()).filter(Boolean);
  if (parts.length >= 2) return { artist: parts[0], title: parts.slice(1).join(" - ") };
  return { artist: "", title: stem };
}

async function checkEngine() {
  const badge = $("#engineState");
  try {
    const response = await fetch(apiUrl("/api/health"), { cache: "no-store" });
    if (!response.ok) throw new Error();
    const health = await response.json();
    state.engineReady = Boolean(health.engine_ready);
    badge.className = `engine-state ${state.engineReady ? "ready" : "missing"}`;
    badge.querySelector("span").textContent = state.engineReady ? `${health.gpu?.name || "本机"} · 分离引擎已就绪` : "本地分离引擎待安装";
    $("#engineHelp").hidden = state.engineReady;
  } catch {
    state.engineReady = false;
    badge.className = "engine-state missing";
    badge.querySelector("span").textContent = "请先运行 start.ps1";
    $("#engineHelp").hidden = false;
  }
  $("#startButton").disabled = !state.engineReady || !state.file;
}

function selectFile(file) {
  if (!file || !(file.type.startsWith("audio/") || /\.(mp3|wav|flac|m4a|aac|ogg)$/i.test(file.name))) {
    showToast("请选择 MP3、WAV、FLAC、M4A、AAC 或 OGG 音频");
    return;
  }
  state.file = file;
  const guessed = guessMetadata(file.name);
  $("#pickedFileName").textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
  $("#titleInput").value = guessed.title;
  $("#artistInput").value = guessed.artist;
  $("#albumInput").value = "";
  $("#trackForm").hidden = false;
  $("#dropZone").hidden = true;
  $("#startButton").disabled = !state.engineReady;
}

function updateProgress(stage, progress, detail) {
  const titles = {
    queued: "等待处理",
    uploading: "读取音乐",
    preparing: "准备音频",
    separating: "分离伴奏",
    separated: "伴奏已生成",
    matching: "匹配同步歌词",
    completed: "制作完成",
    failed: "处理失败"
  };
  $("#processTitle").textContent = titles[stage] || "正在制作";
  $("#processDetail").textContent = detail || "全部音频处理都在本机完成";
  $("#progressPercent").textContent = `${Math.round(progress || 0)}%`;
  $("#progressBar").style.width = `${Math.max(0, Math.min(100, progress || 0))}%`;
  const order = ["uploading", "separating", "matching", "completed"];
  let current = order.indexOf(stage);
  if (["queued", "preparing"].includes(stage)) current = 0;
  if (stage === "separated") current = 2;
  $$("#processSteps li").forEach((item, index) => {
    item.classList.toggle("active", index === current);
    item.classList.toggle("done", index < current || stage === "completed");
  });
}

function uploadJob(file, metadata) {
  return new Promise((resolve, reject) => {
    const query = new URLSearchParams({ mode: "separate", title: metadata.title, artist: metadata.artist, album: metadata.album });
    const request = new XMLHttpRequest();
    request.open("POST", apiUrl(`/api/jobs?${query}`));
    request.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
    request.upload.addEventListener("progress", event => {
      if (event.lengthComputable) updateProgress("uploading", Math.min(10, event.loaded / event.total * 10), "正在把音频交给这台电脑上的分离引擎");
    });
    request.addEventListener("load", () => {
      let payload = {};
      try { payload = JSON.parse(request.responseText); } catch {}
      if (request.status >= 200 && request.status < 300) resolve(payload);
      else reject(new Error(payload.error || `本地服务返回 ${request.status}`));
    });
    request.addEventListener("error", () => reject(new Error("无法连接本地处理服务")));
    request.send(file);
  });
}

const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

async function pollJob(jobId, token) {
  while (token === state.pollToken) {
    const response = await fetch(apiUrl(`/api/jobs/${jobId}`), { cache: "no-store" });
    if (!response.ok) throw new Error("无法读取任务进度");
    const job = await response.json();
    state.job = job;
    updateProgress(job.stage, job.progress, job.detail);
    if (job.status === "failed") throw new Error(job.detail || "制作失败");
    if (job.status === "completed") return job;
    await wait(900);
  }
  throw new Error("任务已取消");
}

async function startProduction() {
  if (!state.file) return showToast("请先选择本地音乐");
  const metadata = {
    title: $("#titleInput").value.trim(),
    artist: $("#artistInput").value.trim(),
    album: $("#albumInput").value.trim()
  };
  if (!metadata.title) return showToast("请填写歌曲名称，以便匹配歌词");
  setView("process");
  $("#processFileName").textContent = state.file.name;
  updateProgress("uploading", 1, "正在读取本地音乐");
  const token = ++state.pollToken;
  try {
    state.job = await uploadJob(state.file, metadata);
    const completed = await pollJob(state.job.id, token);
    showPlayer(completed);
  } catch (error) {
    updateProgress("failed", state.job?.progress || 0, error.message);
    showToast(error.message);
    setTimeout(() => setView("setup"), 1800);
  }
}

function renderLyrics(lines) {
  const list = $("#lyricsList");
  list.replaceChildren();
  lines.forEach((line, index) => {
    const row = document.createElement("div");
    row.className = "lyric-line";
    row.dataset.index = index;
    const time = document.createElement("time");
    time.textContent = formatTime(line.time);
    const text = document.createElement("span");
    text.textContent = line.text;
    row.append(time, text);
    list.append(row);
  });
  state.activeLyric = -1;
}

function updateLyrics() {
  const lines = state.result?.lines || [];
  if (!lines.length) return;
  const adjusted = audio.currentTime + state.lyricOffset;
  let active = -1;
  for (let index = 0; index < lines.length; index += 1) {
    if (lines[index].time <= adjusted) active = index;
    else break;
  }
  if (active === state.activeLyric) return;
  state.activeLyric = active;
  $$(".lyric-line").forEach((line, index) => {
    line.classList.toggle("active", index === active);
    line.classList.toggle("past", index < active);
  });
  if (active >= 0) {
    const target = $(`.lyric-line[data-index="${active}"]`);
    const windowElement = $("#lyricsWindow");
    windowElement.scrollTo({ top: target.offsetTop - windowElement.clientHeight / 2 + target.offsetHeight / 2, behavior: "smooth" });
  }
}

function applyLyricsResult(result) {
  state.result = result;
  const matched = result.lyrics_match?.status === "matched" && result.lines?.length;
  $("#lyricsWindow").hidden = !matched;
  $("#lyricsMissing").hidden = Boolean(matched);
  $("#lyricsSource").textContent = matched ? `同步歌词 · ${result.lyrics_source}` : "未匹配同步歌词";
  $("#playerStatus").textContent = matched ? "伴奏与同步歌词已就绪" : "伴奏已就绪 · 歌词需要确认";
  if (matched) renderLyrics(result.lines);
  else {
    $("#lyricsMissingDetail").textContent = result.lyrics_match?.message || "检查歌曲名称和歌手后重新匹配。";
    $("#retryTitle").value = result.title || "";
    $("#retryArtist").value = result.artist || "";
    $("#retryAlbum").value = result.album || "";
  }
}

function showPlayer(job) {
  state.job = job;
  state.result = job.result;
  state.source = "accompaniment";
  state.lyricOffset = 0;
  $("#lyricsOffset").textContent = "0.0s";
  $("#playerTitle").textContent = job.result.title || job.filename;
  $("#playerArtist").textContent = job.result.artist || "未填写歌手";
  $("#outputPath").textContent = job.result.output_dir;
  $("#outputPath").title = job.result.output_dir;
  $$("[data-source]").forEach(button => button.classList.toggle("active", button.dataset.source === "accompaniment"));
  audio.src = apiUrl(job.result.accompaniment_url);
  audio.volume = Number($("#volumeBar").value);
  applyLyricsResult(job.result);
  setView("player");
}

async function retryLyrics() {
  const button = $("#retryLyricsButton");
  const metadata = { title: $("#retryTitle").value.trim(), artist: $("#retryArtist").value.trim(), album: $("#retryAlbum").value.trim() };
  if (!metadata.title) return showToast("请填写歌曲名称");
  button.disabled = true;
  button.textContent = "正在匹配…";
  try {
    const response = await fetch(apiUrl(`/api/jobs/${state.job.id}/match-lyrics`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(metadata)
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "歌词匹配失败");
    state.job = payload;
    applyLyricsResult(payload.result);
    $("#playerTitle").textContent = payload.result.title;
    $("#playerArtist").textContent = payload.result.artist || "未填写歌手";
    showToast(payload.result.lyrics_match?.message || "歌词匹配完成");
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; button.textContent = "重新联网匹配"; }
}

function switchSource(source) {
  if (!state.result || source === state.source) return;
  const wasPlaying = !audio.paused;
  const position = audio.currentTime;
  state.source = source;
  $$("[data-source]").forEach(button => button.classList.toggle("active", button.dataset.source === source));
  audio.src = apiUrl(source === "vocals" ? state.result.vocals_url : state.result.accompaniment_url);
  audio.addEventListener("loadedmetadata", () => { audio.currentTime = Math.min(position, audio.duration || position); if (wasPlaying) audio.play(); }, { once: true });
}

async function openOutputFolder() {
  try {
    const response = await fetch(apiUrl(`/api/jobs/${state.job.id}/open-folder`), { method: "POST" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "无法打开成品文件夹");
    showToast("已打开成品文件夹");
  } catch (error) { showToast(error.message); }
}

function resetApp() {
  ++state.pollToken;
  audio.pause();
  audio.removeAttribute("src");
  state.file = null;
  state.job = null;
  state.result = null;
  $("#audioInput").value = "";
  $("#trackForm").hidden = true;
  $("#dropZone").hidden = false;
  setView("setup");
}

$("#dropZone").addEventListener("click", () => $("#audioInput").click());
$("#changeFile").addEventListener("click", () => $("#audioInput").click());
$("#audioInput").addEventListener("change", event => selectFile(event.target.files[0]));
$("#dropZone").addEventListener("dragover", event => { event.preventDefault(); event.currentTarget.classList.add("dragging"); });
$("#dropZone").addEventListener("dragleave", event => event.currentTarget.classList.remove("dragging"));
$("#dropZone").addEventListener("drop", event => { event.preventDefault(); event.currentTarget.classList.remove("dragging"); selectFile(event.dataTransfer.files[0]); });
$("#startButton").addEventListener("click", startProduction);
$("#newTrackButton").addEventListener("click", resetApp);
$("#openFolderButton").addEventListener("click", openOutputFolder);
$("#retryLyricsButton").addEventListener("click", retryLyrics);
$$('[data-source]').forEach(button => button.addEventListener("click", () => switchSource(button.dataset.source)));
$("#playButton").addEventListener("click", () => audio.paused ? audio.play() : audio.pause());
$("#backButton").addEventListener("click", () => { audio.currentTime = Math.max(0, audio.currentTime - 10); });
$("#forwardButton").addEventListener("click", () => { audio.currentTime = Math.min(audio.duration || Infinity, audio.currentTime + 10); });
$("#seekBar").addEventListener("input", event => { if (audio.duration) audio.currentTime = Number(event.target.value) / 1000 * audio.duration; });
$("#volumeBar").addEventListener("input", event => { audio.volume = Number(event.target.value); });
$("#lyricsEarlier").addEventListener("click", () => { state.lyricOffset += 0.5; $("#lyricsOffset").textContent = `${state.lyricOffset > 0 ? "+" : ""}${state.lyricOffset.toFixed(1)}s`; updateLyrics(); });
$("#lyricsLater").addEventListener("click", () => { state.lyricOffset -= 0.5; $("#lyricsOffset").textContent = `${state.lyricOffset > 0 ? "+" : ""}${state.lyricOffset.toFixed(1)}s`; updateLyrics(); });

audio.addEventListener("play", () => { $("#playButton").textContent = "Ⅱ"; $("#record").classList.add("playing"); });
audio.addEventListener("pause", () => { $("#playButton").textContent = "▶"; $("#record").classList.remove("playing"); });
audio.addEventListener("loadedmetadata", () => { $("#durationTime").textContent = formatTime(audio.duration); });
audio.addEventListener("timeupdate", () => {
  $("#currentTime").textContent = formatTime(audio.currentTime);
  $("#seekBar").value = audio.duration ? Math.round(audio.currentTime / audio.duration * 1000) : 0;
  updateLyrics();
});
audio.addEventListener("ended", () => { $("#playButton").textContent = "▶"; });
audio.addEventListener("error", () => showToast("音轨无法播放，请确认本地服务仍在运行"));

document.addEventListener("keydown", event => {
  if (event.code === "Space" && document.body.dataset.view === "player" && !["INPUT", "BUTTON"].includes(document.activeElement.tagName)) {
    event.preventDefault();
    audio.paused ? audio.play() : audio.pause();
  }
});

setView("setup");
checkEngine();
