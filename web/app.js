"use strict";

const byId = (id) => document.getElementById(id);
const grid = byId("grid");
const form = byId("controls");
const slider = byId("pressure");
const runButton = byId("try");
const fileInput = byId("import");
const seek = byId("seek");
const pauseButton = byId("pause-replay");
const offlineRuns = window.SPLIT_REPLAYS || null;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const descriptions = {
  archil: "Archil live",
  local: "Local model",
  sumo: "Local SUMO",
  replay: "Local model replay",
};
const signalColors = { G: "#88dfaa", y: "#f3c773", r: "#ee8a7f" };
let configuredMode = "local";
let cards = [];
let busy = false;
let latestReplay = null;
let replayURL = "";
let objectURL = "";
let animationFrame = 0;
let playback = null;

function updateSlider() {
  const value = offlineRuns ? offlineRuns[Number(slider.value)].pressure : Number(slider.value);
  byId("pressure-value").value = value + "%";
  slider.setAttribute("aria-valuetext", value + "%");
  return value;
}

function mapBackground(ctx) {
  ctx.fillStyle = "#242e38";
  ctx.fillRect(0, 0, 600, 250);
  ctx.strokeStyle = "#2e3a46";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 15; x < 600; x += 24) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 250);
  }
  for (let y = 5; y < 250; y += 24) {
    ctx.moveTo(0, y);
    ctx.lineTo(600, y);
  }
  ctx.stroke();

  ctx.fillStyle = "#354452";
  ctx.strokeStyle = "#637180";
  ctx.fillRect(373, 10, 202, 39);
  ctx.strokeRect(373, 10, 202, 39);
  ctx.fillStyle = "#2c3945";
  ctx.fillRect(331, 57, 244, 36);
  ctx.strokeRect(331, 57, 244, 36);
  ctx.beginPath();
  for (let x = 348; x < 575; x += 17) {
    ctx.moveTo(x, 57);
    ctx.lineTo(x, 67);
    ctx.moveTo(x, 82);
    ctx.lineTo(x, 93);
  }
  ctx.stroke();
  ctx.fillStyle = "#293742";
  ctx.strokeStyle = "#3b4d59";
  ctx.fillRect(35, 21, 138, 43);
  ctx.strokeRect(35, 21, 138, 43);
  ctx.fillRect(36, 175, 113, 44);
  ctx.strokeRect(36, 175, 113, 44);
  ctx.fillRect(432, 176, 122, 45);
  ctx.strokeRect(432, 176, 122, 45);

  ctx.fillStyle = "#4b5865";
  ctx.fillRect(0, 104, 600, 42);
  ctx.fillRect(253, 0, 58, 250);
  ctx.fillStyle = "#161d26";
  ctx.fillRect(0, 110, 600, 30);
  ctx.fillRect(261, 0, 42, 250);

  ctx.strokeStyle = "#566675";
  ctx.setLineDash([9, 8]);
  ctx.beginPath();
  for (const [x1, y1, x2, y2] of [[0, 125, 243, 125], [320, 125, 600, 125],
    [282, 0, 282, 100], [282, 150, 282, 250]]) {
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
  }
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = "#b2beca";
  ctx.lineWidth = 2;
  ctx.beginPath();
  for (const [x1, y1, x2, y2] of [[249, 112, 249, 138], [263, 103, 301, 103], [263, 147, 301, 147]]) {
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
  }
  ctx.stroke();

  ctx.font = "600 11px Menlo, monospace";
  ctx.fillStyle = "#d2dbe5";
  ctx.fillText("MAIN ROAD", 30, 93);
  ctx.fillText("SHOPPING CENTRE", 390, 35);
  ctx.fillText("CAR PARK EXIT", 323, 81);
  ctx.fillText("SIDE ROAD", 320, 211);
  ctx.fillStyle = "#b1bfce";
  ctx.fillText("OUTBOUND →", 480, 100);
}

function renderMap(model, now) {
  const { canvas, frame, previous, started } = model;
  const rect = canvas.getBoundingClientRect();
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.max(1, Math.round(rect.width * ratio));
  const height = Math.max(1, Math.round(rect.height * ratio));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(width / 600, 0, 0, height / 250, 0, 0);
  mapBackground(ctx);

  const signals = frame?.signal || "rrr";
  [[245, 151], [315, 152], [246, 98]].forEach(([x, y], i) => {
    ctx.fillStyle = "#111821";
    ctx.fillRect(x - 9, y - 8, 18, 16);
    ctx.fillStyle = signalColors[signals[i]];
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fill();
  });

  if (!frame) return;
  const progress = reduceMotion ? 1 : Math.min(1, (now - started) / 220);
  for (const [id, x, y, angle, stopped] of frame.cars) {
    const from = previous.get(id);
    const lastX = from ? from[1] : x;
    const lastY = from ? from[2] : y;
    let drawX = lastX + (x - lastX) * progress;
    let drawY = lastY + (y - lastY) * progress;
    if (from && (from[3] === 0 || from[3] === 180) && angle === 90) {
      drawX = lastX + (x - lastX) * Math.max(0, progress * 2 - 1);
      drawY = lastY + (y - lastY) * Math.min(1, progress * 2);
    }
    ctx.save();
    ctx.translate(18 + drawX * 1.286, 240 - drawY * .56);
    ctx.rotate(angle * Math.PI / 180);
    ctx.fillStyle = stopped ? "#f3c773" : "#a8d2fb";
    ctx.fillRect(-2.25, -4.5, 4.5, 9);
    ctx.fillStyle = stopped ? "#795c38" : "#36536b";
    ctx.fillRect(-1.25, -2.4, 2.5, 2.8);
    ctx.restore();
  }
}

function animate() {
  if (animationFrame) cancelAnimationFrame(animationFrame);
  function draw(now) {
    for (const card of cards) renderMap(card, now);
    if (!reduceMotion && cards.some((card) => now - card.started < 220)) {
      animationFrame = requestAnimationFrame(draw);
    } else {
      animationFrame = 0;
    }
  }
  animationFrame = requestAnimationFrame(draw);
}

function setPlans(plans) {
  grid.classList.toggle("single", plans.length === 1);
  grid.replaceChildren();
  cards = plans.map((plan) => {
    const node = byId("plan-template").content.firstElementChild.cloneNode(true);
    const canvas = node.querySelector("canvas");
    node.dataset.plan = plan.id;
    node.querySelector(".plan-letter").textContent = plan.id;
    node.querySelector(".plan-letter").hidden = plans.length === 1;
    node.querySelector("h3").textContent = plan.name;
    node.querySelector(".plan-name p").textContent = plan.cycle + "s cycle · " + plan.greens.join(" / ") + "s green";
    canvas.setAttribute("aria-label", "Junction map for " + plan.name);
    grid.append(node);
    return { node, canvas, id: plan.id, previous: new Map(), started: 0, frame: null };
  });
}

function displayFrames(frames, reset) {
  const now = performance.now();
  frames.forEach((frame, index) => {
    const card = cards[index];
    card.previous = new Map(!reset && card.frame ? card.frame.cars.map((car) => [car[0], car]) : []);
    card.frame = frame;
    card.started = reset ? 0 : now;
    for (const cell of card.node.querySelectorAll("[data-key]")) {
      const key = cell.dataset.key;
      cell.textContent = key === "avg" ? frame[key].toFixed(1) : frame[key];
      if (key !== "cleared") {
        const units = document.createElement("span");
        units.textContent = "s";
        cell.append(units);
      }
    }
  });
  const time = Math.max(0, frames[0].t);
  byId("progress").value = time;
  byId("clock").firstChild.textContent = clockText(time) + " ";
  animate();
}

function clockText(time) {
  const minutes = String(Math.floor(time / 60)).padStart(2, "0");
  const seconds = String(time % 60).padStart(2, "0");
  return minutes + ":" + seconds;
}

function stage(message) {
  if (byId("stage").textContent !== message) byId("stage").textContent = message;
}

function mode(value, label = descriptions[value]) {
  byId("mode").textContent = label;
  byId("mode").classList.toggle("live", value === "archil");
}

function setBusy(value) {
  busy = value;
  runButton.disabled = value;
  slider.disabled = value;
  fileInput.disabled = value;
  byId("replay").disabled = value;
  runButton.firstChild.textContent = value ? "Running comparison " : "Try 4 plans ";
}

function reset() {
  byId("notice").hidden = true;
  byId("verdict").hidden = true;
  byId("evidence").hidden = true;
  byId("playback").hidden = true;
  playback = null;
  cards.forEach((card) => {
    card.node.classList.remove("won");
    card.node.querySelector(".flag").hidden = true;
  });
}

function freeze(frame, plans, message) {
  setPlans(plans);
  displayFrames(plans.map(() => frame), true);
  byId("map-heading").textContent = plans.length + " plans · Same starting traffic";
  grid.classList.remove("frozen");
  requestAnimationFrame(() => requestAnimationFrame(() => grid.classList.add("frozen")));
  stage(message);
}

async function showQueue(frames, baseline) {
  setPlans([{ ...baseline, name: "Shopping centre junction" }]);
  byId("map-heading").textContent = "One junction before the split";
  stage("Traffic approaching the junction");
  for (const [index, frame] of frames.entries()) {
    displayFrames([frame], index === 0);
    await delay(reduceMotion ? 55 : 190);
  }
}

function showProof(proof, recorded) {
  const evidence = byId("evidence");
  const timings = proof.timings;
  const msText = value => value.toLocaleString("en-GB") + " ms";
  byId("fork-badge").textContent = timings ? "Forked on Archil in " + msText(timings.fork_api_ms) : "Archil fork capture";
  byId("fork-ready").hidden = !timings;
  if (timings) byId("fork-ready").textContent = "ready in " + (timings.ready_ms / 1000).toFixed(2) + " s";
  const queue = Object.values(proof.queues).reduce((sum, n) => sum + n, 0);
  byId("fork-detail").textContent = (recorded ? "Recorded · " : "") + proof.vehicles + " cars matched across " + proof.matching_copies +
    " sandboxes · " + queue + " queued at " + proof.time + " s";
  const freezeReasons = { fixed: "Fixed fallback", time_cap: "Time cap", side_queue_plateau: "Side-road queue plateau" };
  const fields = [
    ["Freeze time", proof.time + " s"],
    ["Total queue", String(queue)],
    ["Side-road queue", String(proof.queues.side)],
  ];
  if (proof.freeze_reason) fields.push(["Freeze trigger", freezeReasons[proof.freeze_reason]]);
  if (timings) {
    fields.push(["Pause / checkpoint", msText(timings.pause_ms)],
      ["Fork API only", msText(timings.fork_api_ms)],
      ["Boot and reachability", msText(timings.boot_reachable_ms)],
      ["Reconnect and verify", msText(timings.state_verified_ms)],
      ["Freeze to verification", msText(timings.freeze_to_verified_ms)]);
  } else {
    fields.push(["Legacy pause through startup", msText(proof.fork_wall_ms)]);
  }
  for (const [label, hash] of [["Vehicle positions", proof.positions_sha256],
    ["Future arrivals", proof.arrivals_sha256], ["Process memory", proof.memory_sha256]]) {
    fields.push([label, hash.slice(0, 10), hash]);
  }
  const facts = byId("fork-facts");
  facts.replaceChildren();
  for (const [label, value, fullValue] of fields) {
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value;
    if (fullValue) detail.title = fullValue;
    facts.append(term, detail);
  }
  evidence.hidden = false;
}

function showWinner(winner, link) {
  for (const card of cards) {
    card.node.classList.toggle("won", card.id === winner.id);
    card.node.querySelector(".flag").hidden = card.id !== winner.id;
  }
  byId("winner-label").textContent = "Recommended · Plan " + winner.id + " · " + winner.name;
  byId("sentence").textContent = winner.sentence;
  byId("download").href = link;
  byId("verdict").hidden = false;
  stage("Comparison complete");
}

function setDownload(replay) {
  if (objectURL) URL.revokeObjectURL(objectURL);
  objectURL = URL.createObjectURL(new Blob([JSON.stringify(replay)], { type: "application/json" }));
  return objectURL;
}

function replayData(data) {
  const validPlan = (plan) => ["A", "B", "C", "D"].includes(plan?.id)
    && typeof plan.name === "string" && Number.isFinite(plan.cycle)
    && Array.isArray(plan.greens) && plan.greens.length === 3 && plan.greens.every(Number.isFinite);
  const validCar = (car) => Array.isArray(car) && car.length === 5 && typeof car[0] === "string"
    && car.slice(1, 4).every(Number.isFinite) && typeof car[4] === "boolean";
  const validFrame = (frame, index) => frame?.t === index * 5 && /^[Gyr]{3}$/.test(frame.signal)
    && [frame.avg, frame.side, frame.cleared].every(Number.isFinite)
    && Array.isArray(frame.cars) && frame.cars.length < 1000 && frame.cars.every(validCar);
  if (data?.version !== 1 || !Array.isArray(data.plans) || ![2, 4].includes(data.plans.length)
      || !data.plans.every(validPlan) || new Set(data.plans.map((p) => p.id)).size !== data.plans.length
      || !Array.isArray(data.rounds) || data.rounds.length !== 61
      || !data.rounds.every((round, i) => Array.isArray(round) && round.length === data.plans.length
        && round.every((frame) => validFrame(frame, i)))
      || !data.plans.some((plan) => plan.id === data.winner?.id && plan.name === data.winner?.name)
      || typeof data.winner.sentence !== "string") {
    throw new Error("This file is not a complete Split Second replay.");
  }
  const timingKeys = ["pause_ms", "fork_api_ms", "boot_reachable_ms", "state_verified_ms", "ready_ms", "freeze_to_verified_ms"];
  const validTimings = data.proof?.timings
    ? timingKeys.every(key => Number.isFinite(data.proof.timings[key]) && data.proof.timings[key] >= 0)
    : Number.isFinite(data.proof?.fork_wall_ms);
  if (data.mode === "archil"
      && (!validTimings || !Number.isFinite(data.proof?.queues?.side)
        || ![data.proof?.positions_sha256, data.proof?.arrivals_sha256, data.proof?.memory_sha256]
          .every((hash) => typeof hash === "string" && /^[a-f0-9]{64}$/.test(hash)))) {
    throw new Error("This Archil replay is missing its fork evidence.");
  }
  return data;
}

function showPosition(index, immediate) {
  playback.index = index;
  seek.value = index;
  seek.title = clockText(playback.rounds[index][0].t);
  byId("seek-time").value = seek.title;
  displayFrames(playback.rounds[index], immediate);
}

async function play(data) {
  const replay = replayData(data);
  latestReplay = replay;
  replayURL = "";
  const label = { archil: "Archil recording", sumo: "Local SUMO replay", local: "Local model replay" };
  mode("replay", label[replay.mode] || "Replay");
  if (replay.warmup?.length) await showQueue(replay.warmup, replay.plans[0]);
  freeze(replay.rounds[0][0], replay.plans, "Snapshot frozen");
  await delay(reduceMotion ? 100 : 850);
  if (replay.mode === "archil") showProof(replay.proof, true);
  byId("map-heading").textContent = replay.plans.length + " signal plans";
  stage("Playing the comparison");
  playback = { rounds: replay.rounds, index: 0, paused: false };
  pauseButton.disabled = false;
  pauseButton.textContent = "Pause";
  seek.max = replay.rounds.length - 1;
  showPosition(0, true);
  byId("playback").hidden = false;
  while (playback.index < replay.rounds.length - 1) {
    await delay(reduceMotion ? 55 : 220);
    if (!playback.paused && playback.index < replay.rounds.length - 1) {
      showPosition(playback.index + 1, false);
    }
  }
  pauseButton.disabled = true;
  showWinner(replay.winner, setDownload(replay));
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "Could not reach the comparison server.");
  return body;
}

async function runLive(pressure) {
  mode(configuredMode);
  stage(configuredMode === "archil" ? "Starting Archil" : "Loading traffic");
  const run = await api("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pressure }),
  });
  let cursor = 0;
  for (;;) {
    const reply = await api("/api/runs/" + run.id + "?cursor=" + cursor);
    cursor = reply.cursor;
    for (const event of reply.events) {
      switch (event.event) {
        case "stage":
          if (event.stage === "reconnecting") stage("Connecting to the forked sandboxes");
          break;
        case "freeze":
          if (event.warmup?.length) await showQueue(event.warmup, event.plans[0]);
          freeze(event.frame, event.plans, configuredMode === "archil" ? "Frozen · creating forks" : "Snapshot frozen");
          await delay(reduceMotion ? 50 : 850);
          break;
        case "proof":
          showProof(event, false);
          stage(event.matching_copies + " Archil sandboxes matched");
          await delay(reduceMotion ? 50 : 450);
          break;
        case "frames":
          stage("Comparing signals");
          byId("map-heading").textContent = cards.length + " signal plans";
          displayFrames(event.frames, false);
          if (reply.events.length > 1) await delay(reduceMotion ? 40 : 160);
          break;
        case "result":
          latestReplay = null;
          replayURL = event.replay;
          showWinner(event.winner, event.replay);
          return;
        case "error":
          throw new Error(event.message);
      }
    }
    if (reply.done) throw new Error("The run ended before producing a result.");
    await delay(190);
  }
}

async function runTask(action) {
  if (busy) return;
  reset();
  setBusy(true);
  try {
    await action();
  } catch (error) {
    byId("notice").textContent = error.message;
    byId("notice").hidden = false;
    stage("Comparison paused");
  } finally {
    setBusy(false);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const pressure = updateSlider();
  runTask(() => offlineRuns ? play(offlineRuns[Number(slider.value)]) : runLive(pressure));
});
slider.addEventListener("input", updateSlider);
pauseButton.addEventListener("click", () => {
  playback.paused = !playback.paused;
  pauseButton.textContent = playback.paused ? "Resume" : "Pause";
  stage(playback.paused ? "Replay paused" : "Playing the comparison");
});
seek.addEventListener("input", () => showPosition(Number(seek.value), true));
byId("replay").addEventListener("click", () => runTask(async () => {
  await play(latestReplay || await api(replayURL));
}));
fileInput.addEventListener("change", () => runTask(async () => {
  const file = fileInput.files[0];
  fileInput.value = "";
  if (!file) return;
  if (file.size > 12 * 1024 * 1024) throw new Error("Choose a replay JSON smaller than 12 MB.");
  await play(JSON.parse(await file.text()));
}));
window.addEventListener("resize", animate);

async function initialize() {
  try {
    if (offlineRuns) {
      slider.min = 0;
      slider.max = offlineRuns.length - 1;
      const defaultIndex = offlineRuns.findIndex((run) => run.pressure === 35);
      slider.value = Math.max(0, defaultIndex);
      const preview = offlineRuns[Number(slider.value)];
      setPlans([{ ...preview.plans[0], name: "Shopping centre junction" }]);
      displayFrames([preview.warmup?.[0] || preview.rounds[0][0]], true);
      mode("replay", preview.mode === "archil" ? "Archil recording" : "Local model replay");
    } else {
      const config = await api("/api/config");
      configuredMode = config.mode;
      setPlans([{ ...config.preview.plans[0], name: "Shopping centre junction" }]);
      displayFrames([config.preview.frame], true);
      mode(configuredMode);
    }
    updateSlider();
    setBusy(false);
  } catch (error) {
    byId("notice").textContent = error.message;
    byId("notice").hidden = false;
    stage("Preview unavailable");
  }
}

initialize();
