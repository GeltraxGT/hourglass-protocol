"use strict";
/* Hourglass Protocol demo: in-browser simulation.
   Miniature of CONTRACT.md: neck_width=3, sand_budget=60, flip_ticks=4,
   clog_ticks=2, grains size 1..6, aging promotion after 40 ticks.
   Hourglass: smallest-first (ties: deadline, then id), total <= neck,
   an oversize grain (> neck) passes alone and clogs the neck afterwards;
   sand is consumed by size; when sand < smallest waiting grain, flip
   (no flow while flipping) and refill. EDF: earliest deadline first,
   neck units/tick, no budget or flip. Token bucket: FIFO, rate
   3*60/(60+4*3) = 2.5 units/tick, burst 3; an oversize grain passes
   when the bucket is full and the bucket goes into debt.
   Miss = completion tick > deadline. Workload is seeded, so resetting
   or switching policy replays identical arrivals. */
(function () {
  var NECK = 3, BUDGET = 60, FLIP_TICKS = 4, CLOG_TICKS = 2, AGING = 40;
  var TOKEN_RATE = NECK * BUDGET / (BUDGET + FLIP_TICKS * NECK); // 2.5
  var TOKEN_BURST = NECK;
  var TENANTS = ["A", "B", "C", "D"];
  var NOTES = {
    hourglass: "Hourglass: smallest grains first, sand budget 60, flipping costs " +
      FLIP_TICKS + " idle ticks, oversize grains clog for " + CLOG_TICKS + " ticks.",
    edf: "EDF: earliest deadline first, " + NECK + " units per tick, no sand budget, no flips.",
    token_bucket: "Token bucket: FIFO at " + TOKEN_RATE + " units per tick, burst " +
      TOKEN_BURST + ", no flips. Oversize grains pass on a full bucket, into debt."
  };

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  var canvas = document.getElementById("glass");
  var ctx = canvas.getContext("2d");
  var els = {};
  ["status", "detail", "queue", "log", "policy-note", "motion-note",
   "c-completed", "c-misses", "c-flips", "c-waiting", "c-sand", "c-sand-label",
   "c-tick", "btn-pause", "speed"].forEach(function (id) {
    els[id] = document.getElementById(id);
  });

  var state = null;
  var timer = null;
  var lastTickAt = 0;

  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function makeGrain(rng, id, arrival, forcedSize) {
    var r = rng();
    var size = forcedSize || (r < 0.34 ? 1 : r < 0.62 ? 2 : r < 0.82 ? 3 :
      r < 0.92 ? 4 : r < 0.97 ? 5 : 6);
    return {
      id: id, tenant: TENANTS[Math.floor(rng() * TENANTS.length)],
      size: size, arrival: arrival,
      deadline: arrival + 12 + Math.floor(rng() * 16)
    };
  }

  function reset(policy) {
    var rng = mulberry32(42);
    state = {
      policy: policy || (state && state.policy) || "hourglass",
      tick: 0, queue: [], nextId: 1, rng: rng,
      sand: BUDGET, tokens: TOKEN_BURST,
      flipping: 0, clogging: 0, flipStartedAt: 0,
      completed: 0, misses: 0, flips: 0, clogTotal: 0,
      flowing: [], lastEvent: "Simulation reset with the seeded workload.",
      paused: state ? state.paused : false
    };
    for (var i = 0; i < 12; i++) {
      state.queue.push(makeGrain(rng, state.nextId++, 0));
    }
    els.log.innerHTML = "";
    log("Reset: 12 grains queued, policy " + state.policy + ".");
    render();
  }

  function arrivals() {
    if (state.tick > 0 && state.tick % 2 === 0) {
      var n = state.rng() < 0.45 ? 2 : 1;
      for (var i = 0; i < n; i++) {
        state.queue.push(makeGrain(state.rng, state.nextId++, state.tick));
      }
    }
  }

  function byDeadline(a, b) { return a.deadline - b.deadline || a.id - b.id; }

  function selectHourglass() {
    var aged = state.queue.filter(function (g) { return state.tick - g.arrival > AGING; })
      .sort(byDeadline);
    var rest = state.queue.filter(function (g) { return state.tick - g.arrival <= AGING; })
      .sort(function (a, b) { return a.size - b.size || byDeadline(a, b); });
    var ordered = aged.concat(rest);
    var picked = [], used = 0;
    for (var i = 0; i < ordered.length; i++) {
      var g = ordered[i];
      if (g.size > NECK) {
        var onlyOversizeLeft = ordered.every(function (x) { return x.size > NECK; });
        var promoted = state.tick - g.arrival > AGING;
        if (!picked.length && (promoted || onlyOversizeLeft) && g.size <= state.sand) {
          picked.push(g); used += g.size; break;
        }
        continue;
      }
      if (used + g.size <= NECK && used + g.size <= state.sand) {
        picked.push(g); used += g.size;
      }
    }
    return picked;
  }

  function selectEdf() {
    var ordered = state.queue.slice().sort(byDeadline);
    var picked = [], used = 0;
    for (var i = 0; i < ordered.length; i++) {
      var g = ordered[i];
      if (g.size > NECK) {
        if (!picked.length && i === 0) { picked.push(g); break; }
        continue;
      }
      if (used + g.size <= NECK) { picked.push(g); used += g.size; }
    }
    return picked;
  }

  function selectTokenBucket() {
    state.tokens = Math.min(TOKEN_BURST, state.tokens + TOKEN_RATE);
    var ordered = state.queue.slice().sort(function (a, b) {
      return a.arrival - b.arrival || a.id - b.id;
    });
    var picked = [];
    for (var i = 0; i < ordered.length; i++) {
      var g = ordered[i];
      if (g.size <= state.tokens || (g.size > TOKEN_BURST && state.tokens >= TOKEN_BURST)) {
        picked.push(g);
        state.tokens -= g.size;
      } else {
        break; // strict FIFO: head of line blocks the rest
      }
    }
    return picked;
  }

  function complete(picked) {
    var ids = {};
    picked.forEach(function (g) { ids[g.id] = true; });
    state.queue = state.queue.filter(function (g) { return !ids[g.id]; });
    var missed = 0, oversize = false;
    picked.forEach(function (g) {
      state.completed += 1;
      if (state.tick > g.deadline) { state.misses += 1; missed += 1; }
      if (g.size > NECK) oversize = true;
      if (state.policy === "hourglass") state.sand -= g.size;
    });
    state.flowing = picked;
    var sizes = picked.map(function (g) { return "#" + g.id + " (size " + g.size + ")"; }).join(", ");
    var msg = "Completed " + sizes + "." +
      (missed ? " " + missed + " missed its deadline." : "");
    if (oversize && state.policy === "hourglass") {
      state.clogging = CLOG_TICKS;
      state.clogTotal += CLOG_TICKS;
      msg += " Oversize grain clogged the neck for " + CLOG_TICKS + " ticks.";
    }
    return msg;
  }

  function tick() {
    lastTickAt = performance.now();
    arrivals();
    state.flowing = [];
    var msg;
    if (state.flipping > 0) {
      state.flipping -= 1;
      if (state.flipping === 0) {
        state.sand = BUDGET;
        msg = "Flip finished. Sand refilled to " + BUDGET + "; flow resumes next tick.";
        log(msg);
      } else {
        msg = "Flipping the hourglass: no flow, " + state.flipping + " tick(s) to go.";
      }
    } else if (state.clogging > 0) {
      state.clogging -= 1;
      msg = state.clogging === 0
        ? "Clog cleared this tick; flow resumes next tick."
        : "Neck clogged by an oversize grain: no flow, " +
          state.clogging + " tick(s) to go.";
      if (state.clogging === 0) log("Clog cleared.");
    } else if (!state.queue.length) {
      msg = "Queue empty. Waiting for the next grains to arrive.";
      if (state.policy === "token_bucket") {
        state.tokens = Math.min(TOKEN_BURST, state.tokens + TOKEN_RATE);
      }
    } else if (state.policy === "hourglass" &&
               (state.sand === 0 ||
                state.sand < Math.min.apply(null, state.queue.map(function (g) { return g.size; })))) {
      state.flips += 1;
      state.flipping = FLIP_TICKS - 1; // this tick is the first idle flip tick
      state.flipStartedAt = performance.now();
      msg = "Sand too low for the smallest waiting grain, so the glass flips: " +
        FLIP_TICKS + " idle ticks (flip #" + state.flips + ").";
      log(msg);
    } else {
      var picked = state.policy === "hourglass" ? selectHourglass() :
        state.policy === "edf" ? selectEdf() : selectTokenBucket();
      if (picked.length) {
        msg = complete(picked);
        if (state.clogging > 0) log(msg);
      } else if (state.policy === "token_bucket") {
        msg = "Token bucket too empty for the head grain (size " +
          state.queue.slice().sort(function (a, b) { return a.arrival - b.arrival; })[0].size +
          "); tokens refill at " + TOKEN_RATE + " per tick.";
      } else {
        msg = "Nothing fits the neck this tick.";
      }
    }
    state.lastEvent = msg;
    state.tick += 1;
    render();
  }

  function log(text) {
    var li = document.createElement("li");
    li.textContent = "Tick " + state.tick + ": " + text;
    els.log.insertBefore(li, els.log.firstChild);
    while (els.log.children.length > 8) els.log.removeChild(els.log.lastChild);
  }

  function sandFraction() {
    if (state.policy === "hourglass") return state.sand / BUDGET;
    if (state.policy === "token_bucket") {
      return Math.max(0, Math.min(1, state.tokens / TOKEN_BURST));
    }
    return Math.max(0.08, 1 - state.queue.length / 24);
  }

  function render() {
    els["c-completed"].textContent = state.completed;
    els["c-misses"].textContent = state.misses;
    els["c-flips"].textContent = state.flips;
    els["c-waiting"].textContent = state.queue.length;
    els["c-tick"].textContent = state.tick;
    if (state.policy === "hourglass") {
      els["c-sand"].textContent = state.sand;
      els["c-sand-label"].textContent = "Sand left";
    } else if (state.policy === "token_bucket") {
      els["c-sand"].textContent = state.tokens.toFixed(1);
      els["c-sand-label"].textContent = "Tokens";
    } else {
      els["c-sand"].textContent = "—";
      els["c-sand-label"].textContent = "No budget";
    }
    els.status.textContent = state.lastEvent;
    els.detail.textContent =
      "Policy " + state.policy.replace("_", " ") + " · tick " + state.tick +
      " · " + state.queue.length + " waiting · clog ticks so far " + state.clogTotal +
      (state.paused ? " · paused" : "");
    els["policy-note"].textContent = NOTES[state.policy];
    els.queue.innerHTML = "";
    state.queue.slice(0, 28).forEach(function (g) {
      var li = document.createElement("li");
      var waited = state.tick - g.arrival;
      li.textContent = "#" + g.id + " · size " + g.size + " · tenant " + g.tenant +
        " · due " + g.deadline + (waited > AGING ? " · aged, promoted" : "");
      if (g.size > NECK) li.className = "oversize";
      else if (waited > AGING) li.className = "aged";
      els.queue.appendChild(li);
    });
    if (state.queue.length > 28) {
      var more = document.createElement("li");
      more.textContent = "+" + (state.queue.length - 28) + " more";
      els.queue.appendChild(more);
    }
    if (!state.queue.length) {
      var empty = document.createElement("li");
      empty.textContent = "queue empty";
      els.queue.appendChild(empty);
    }
    draw(performance.now());
  }

  function draw(now) {
    var dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    var ink = dark ? "#f3e9d2" : "#241d12";
    var line = dark ? "#8a744a" : "#7a4d12";
    var sand = dark ? "#e8ad45" : "#d99a2b";
    var bad = dark ? "#ff9a9a" : "#9b2c2c";
    var W = canvas.width, H = canvas.height, cx = W / 2;
    ctx.clearRect(0, 0, W, H);

    // Flip rotation: animate across the flip ticks unless reduced motion.
    var angle = 0;
    if (state.flipping > 0 && !reduced.matches) {
      var interval = Number(els.speed.value) || 650;
      var elapsed = (FLIP_TICKS - 1 - state.flipping) +
        Math.min(1, (now - lastTickAt) / interval);
      // Rotate 0 -> PI across the flip; on completion the refilled sand
      // is drawn on top again (the glass is symmetric).
      angle = Math.min(1, elapsed / FLIP_TICKS) * Math.PI;
    }

    ctx.save();
    ctx.translate(cx, 250);
    ctx.rotate(angle);
    ctx.translate(-cx, -250);

    // Caps
    ctx.fillStyle = line;
    ctx.fillRect(cx - 130, 38, 260, 16);
    ctx.fillRect(cx - 130, 446, 260, 16);
    // Bulbs
    ctx.strokeStyle = line; ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(cx - 115, 54);
    ctx.bezierCurveTo(cx - 115, 160, cx - 16, 200, cx - 10, 250);
    ctx.bezierCurveTo(cx - 16, 300, cx - 115, 340, cx - 115, 446);
    ctx.lineTo(cx + 115, 446);
    ctx.bezierCurveTo(cx + 115, 340, cx + 16, 300, cx + 10, 250);
    ctx.bezierCurveTo(cx + 16, 200, cx + 115, 160, cx + 115, 54);
    ctx.closePath(); ctx.stroke();

    // Sand: top level falls, bottom pile grows (hourglass); other policies
    // show token level / queue pressure in the same glass.
    var frac = sandFraction();
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(cx - 112, 57);
    ctx.bezierCurveTo(cx - 112, 158, cx - 15, 198, cx - 9, 248);
    ctx.lineTo(cx + 9, 248);
    ctx.bezierCurveTo(cx + 15, 198, cx + 112, 158, cx + 112, 57);
    ctx.closePath(); ctx.clip();
    var topY = 248 - frac * 185;
    ctx.fillStyle = sand;
    ctx.fillRect(cx - 115, topY, 230, 248 - topY);
    ctx.restore();

    ctx.save();
    ctx.beginPath();
    ctx.moveTo(cx - 9, 252);
    ctx.bezierCurveTo(cx - 15, 302, cx - 112, 342, cx - 112, 443);
    ctx.lineTo(cx + 112, 443);
    ctx.bezierCurveTo(cx + 112, 342, cx + 15, 302, cx + 9, 252);
    ctx.closePath(); ctx.clip();
    var pileH = (1 - frac) * 150;
    ctx.fillStyle = sand;
    ctx.beginPath();
    ctx.moveTo(cx - 115, 446);
    ctx.lineTo(cx, 446 - pileH);
    ctx.lineTo(cx + 115, 446);
    ctx.closePath(); ctx.fill();
    ctx.restore();

    // Falling stream / clog plug at the neck.
    if (state.clogging > 0) {
      ctx.fillStyle = bad;
      ctx.beginPath(); ctx.arc(cx, 250, 13, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = bad; ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(cx - 22, 228); ctx.lineTo(cx + 22, 272);
      ctx.moveTo(cx + 22, 228); ctx.lineTo(cx - 22, 272);
      ctx.stroke();
    } else if (state.flowing.length && state.flipping === 0) {
      ctx.fillStyle = sand;
      for (var i = 0; i < 14; i++) {
        var t = reduced.matches ? i / 14 :
          ((now / 420 + i / 14) % 1);
        var y = 205 + t * 190;
        var spread = y < 250 ? (250 - y) / 9 : (y - 250) / 14;
        var x = cx + Math.sin(i * 12.9898) * Math.min(9, spread);
        ctx.beginPath(); ctx.arc(x, y, 2.4, 0, Math.PI * 2); ctx.fill();
      }
    }
    ctx.restore();

    // Labels outside the rotating glass.
    ctx.fillStyle = ink;
    ctx.font = "600 17px system-ui, sans-serif";
    ctx.textAlign = "center";
    var caption = state.flipping > 0 ? "FLIPPING — no flow" :
      state.clogging > 0 ? "CLOGGED — no flow" :
      state.policy === "hourglass" ? "Sand " + state.sand + " / " + BUDGET :
      state.policy === "token_bucket" ? "Tokens " + state.tokens.toFixed(1) + " / " + TOKEN_BURST :
      "EDF — no sand budget";
    ctx.fillText(caption, cx, 28);

    // Waiting grains as circles under the glass.
    ctx.font = "12px system-ui, sans-serif";
    var shown = state.queue.slice(0, 18);
    shown.forEach(function (g, idx) {
      var x = 34 + (idx % 9) * 47;
      var y = 492 + Math.floor(idx / 9) * 34;
      var r = 7 + g.size * 1.8;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fillStyle = sand; ctx.fill();
      ctx.strokeStyle = g.size > NECK ? bad : line;
      ctx.lineWidth = g.size > NECK ? 3 : 1.5; ctx.stroke();
      ctx.fillStyle = ink;
      ctx.fillText(String(g.size), x, y + 4);
    });
    if (state.queue.length > shown.length) {
      ctx.fillStyle = ink; ctx.textAlign = "left";
      ctx.fillText("+" + (state.queue.length - shown.length) + " waiting", 330, 540);
    }
  }

  function frame(now) {
    if (!reduced.matches) draw(now);
    requestAnimationFrame(frame);
  }

  function setPaused(paused) {
    state.paused = paused;
    els["btn-pause"].textContent = paused ? "Resume" : "Pause";
    els["btn-pause"].setAttribute("aria-pressed", String(paused));
    if (timer) { clearInterval(timer); timer = null; }
    if (!paused) timer = setInterval(tick, Number(els.speed.value));
    render();
  }

  function addGrain(forcedSize) {
    var g = makeGrain(state.rng, state.nextId++, state.tick, forcedSize);
    state.queue.push(g);
    state.lastEvent = "Added grain #" + g.id + " (size " + g.size +
      ", tenant " + g.tenant + ", due tick " + g.deadline + ").";
    log(state.lastEvent);
    render();
  }

  document.querySelectorAll("[data-policy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.querySelectorAll("[data-policy]").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      var wasPaused = state.paused;
      reset(btn.getAttribute("data-policy"));
      state.lastEvent = "Policy switched to " + state.policy +
        "; workload reset so counters compare on identical arrivals.";
      log(state.lastEvent);
      setPaused(wasPaused);
    });
  });
  els["btn-pause"].addEventListener("click", function () { setPaused(!state.paused); });
  document.getElementById("btn-step").addEventListener("click", function () {
    if (!state.paused) setPaused(true);
    tick();
  });
  document.getElementById("btn-reset").addEventListener("click", function () {
    var wasPaused = state.paused;
    reset(state.policy);
    setPaused(wasPaused);
  });
  document.getElementById("btn-grain").addEventListener("click", function () { addGrain(0); });
  document.getElementById("btn-oversize").addEventListener("click", function () { addGrain(6); });
  els.speed.addEventListener("change", function () {
    if (!state.paused) setPaused(false);
  });

  document.addEventListener("keydown", function (ev) {
    var tag = (ev.target && ev.target.tagName) || "";
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (ev.key === " " && tag !== "BUTTON") {
      ev.preventDefault(); setPaused(!state.paused);
    } else if (ev.key === "s" || ev.key === "S") {
      if (!state.paused) setPaused(true);
      tick();
    } else if (ev.key === "r" || ev.key === "R") {
      var wasPaused = state.paused; reset(state.policy); setPaused(wasPaused);
    } else if (ev.key === "g" || ev.key === "G") addGrain(0);
    else if (ev.key === "o" || ev.key === "O") addGrain(6);
    else if (["1", "2", "3"].indexOf(ev.key) >= 0) {
      var btns = document.querySelectorAll("[data-policy]");
      btns[Number(ev.key) - 1].click();
    }
  });

  function motionNote() {
    els["motion-note"].textContent = reduced.matches
      ? "Reduced motion is on: flip rotation and falling-sand animation are disabled; ticks and counters still update."
      : "Motion follows your system setting; with prefers-reduced-motion the flip and falling sand are not animated.";
  }
  if (reduced.addEventListener) reduced.addEventListener("change", function () { motionNote(); render(); });
  motionNote();

  // Snapshot hook for headless verification.
  window.__hourglass = function () {
    return {
      policy: state.policy, tick: state.tick, completed: state.completed,
      misses: state.misses, flips: state.flips, waiting: state.queue.length,
      sand: state.sand, tokens: state.tokens, flipping: state.flipping,
      clogging: state.clogging, clogTotal: state.clogTotal, paused: state.paused,
      status: state.lastEvent
    };
  };

  reset("hourglass");
  document.getElementById("loading").classList.add("hidden");
  document.getElementById("app").classList.remove("hidden");
  setPaused(false);
  requestAnimationFrame(frame);
})();
