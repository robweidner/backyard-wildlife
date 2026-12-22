"use strict";

// One entry per species in the last five minutes, even for repeated calls.
window.createChorus = function ({ sound, draw, isBackground }) {
  const span = 300;
  const turn = 12000;
  const bar = $("bar");
  bar.insertAdjacentHTML(
    "beforebegin",
    `
    <div id="chorus" hidden>
      <button id="recentBirds" aria-haspopup="dialog">
        <strong id="chorusCount"></strong><small>Last 5 min ›</small>
      </button>
      <div id="flock" role="group" aria-label="Recently matched species"></div>
      <button id="cycle" hidden>Pause</button>
      <button id="quiz" hidden aria-haspopup="dialog">Name that bird</button>
    </div>
    <dialog id="roster" aria-labelledby="rosterTitle">
      <div class="line"><div><div class="over">Last 5 minutes</div>
        <h2 id="rosterTitle">Birds in the yard</h2></div>
        <button id="closeRoster">Close</button></div>
      <div id="rosterList"></div>
      <div class="help">Each species appears once. Possible calls stay out of the count. A background match is another possible caller in the same three seconds. Louder birds can hide quieter ones.</div>
    </dialog>
    <dialog id="birdQuiz" aria-labelledby="quizTitle">
      <div class="line">
        <div><div class="over">Match a recorded call</div><h2 id="quizTitle">Name that bird</h2></div>
        <button id="closeQuiz">Close</button>
      </div>
      <div id="choices"></div>
      <p id="verdict" role="status"></p>
      <div class="line"><button id="hearCall">Hear call</button>
        <button id="nextRound">Next call</button></div>
    </dialog>`,
  );

  const strip = $("chorus"),
    flock = $("flock"),
    roster = $("roster");
  const quiz = $("birdQuiz"),
    hear = $("hearCall"),
    choices = $("choices");
  const guide = window.birdGuide;
  let recent = new Map(),
    current,
    held = false,
    due = 0,
    fact = 0;
  let clips = [],
    illustrated = new Map(),
    round,
    lastClip;
  let history = false;

  function photo(taxon) {
    const image = new Image();
    image.alt = "";
    image.src = "guide/" + guide[taxon].file;
    return image;
  }

  function refreshGroups(rows, now) {
    const next = new Map();
    for (let i = rows.length - 1; i >= 0; --i) {
      const row = rows[i],
        [at, id] = row;
      if (at <= now - span) break;
      if (!next.has(id))
        next.set(id, { row, count: 0, visits: recent.get(id)?.visits || 0 });
      next.get(id).count++;
    }
    // Keep the queue in place while incoming calls update its timestamps.
    for (const id of recent.keys()) if (!next.has(id)) recent.delete(id);
    for (const [id, group] of next) recent.set(id, group);
    const previous = current?.[1];
    current = recent.get(previous)?.row;
    if (!current && recent.size) {
      current = next.values().next().value.row;
      recent.get(current[1]).visits = 1;
      held = false;
      due = Date.now() + turn;
      fact = 0;
    }
    if (recent.size < 2) held = false;
  }

  function focus(id, pause) {
    if (!recent.has(id)) return;
    current = recent.get(id).row;
    recent.get(id).visits = 1;
    held = pause && recent.size > 1;
    fact = 0;
    due = Date.now() + turn;
    draw();
    reveal();
  }

  function reveal() {
    const active = flock.querySelector('[aria-pressed="true"]');
    if (active && flock.scrollWidth > flock.clientWidth)
      active.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  window.addEventListener("resize", reveal);

  function relative(t, now) {
    const age = Math.max(0, Math.floor(now - t));
    if (age < 5) return "Just now";
    return age < 60 ? age + "s ago" : Math.floor(age / 60) + " min ago";
  }

  function list(group, now) {
    const existing = new Map(
      [...group.children].map((el) => [el.dataset.taxon, el]),
    );
    for (const [id, { row, count }] of recent) {
      let b = existing.get(id);
      if (!b) {
        b = document.createElement("button");
        b.dataset.taxon = id;
        if (guide[id]) b.append(photo(id));
        const label = document.createElement("span");
        label.append(
          document.createElement("b"),
          document.createElement("small"),
        );
        label.firstChild.textContent = row[2];
        b.append(label);
        b.onclick = () => {
          if (roster.open) roster.close();
          sound.stop();
          focus(id, true);
        };
        group.append(b);
      }
      b.classList.toggle("justMatched", row[0] > now - 10 && row[0] <= now + 3);
      const active = id === current[1];
      b.setAttribute("aria-pressed", String(active));
      b.lastChild.lastChild.textContent =
        relative(row[0], now) +
        (isBackground(row) ? " · Background" : "") +
        (group === flock
          ? ""
          : " · " + count + (count === 1 ? " match" : " matches"));
      existing.delete(id);
    }
    for (const b of existing.values()) b.remove();
  }

  $("recentBirds").onclick = () => {
    list($("rosterList"), Date.now() / 1000);
    roster.showModal();
  };
  $("closeRoster").onclick = () => roster.close();
  $("cycle").onclick = () => {
    held = !held;
    due = Date.now() + turn;
    draw();
  };

  // The normal polling loop refreshes counts. Only the independent clock
  // advances the spotlight, so busy or alternating calls cannot take it over.
  setInterval(() => {
    if (history || document.hidden || !current) return;
    for (const b of flock.querySelectorAll(".justMatched")) {
      if (!(recent.get(b.dataset.taxon)?.row[0] > Date.now() / 1000 - 10))
        b.classList.remove("justMatched");
    }
    const now = Date.now();
    if ([...recent.values()].some((g) => g.row[0] <= now / 1000 - span)) {
      draw();
      return;
    }
    if (document.querySelector("dialog[open]") || sound.busy) {
      due = now + turn;
      return;
    }
    if (now < due) return;
    if (!held && recent.size > 1) {
      const ids = [...recent.keys()];
      const id = ids[(ids.indexOf(current[1]) + 1) % ids.length];
      const group = recent.get(id);
      current = group.row;
      due = now + turn;
      fact = group.visits++;
      draw();
      reveal();
    } else {
      fact++;
      due = now + 20000;
      draw();
    }
  }, 1000);

  function closeRound() {
    if (!round) return;
    round = null;
    sound.stop();
    choices.replaceChildren();
    $("verdict").textContent = "";
  }

  function shuffled(items) {
    for (let i = items.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [items[i], items[j]] = [items[j], items[i]];
    }
    return items;
  }

  function nextRound() {
    closeRound();
    if (!clips.length) {
      quiz.close();
      return;
    }
    const other = clips.filter((r) => r[1] !== lastClip?.[1]);
    const pool = other.length
      ? other
      : clips.filter((r) => r[0] !== lastClip?.[0]);
    const row = shuffled(pool)[0] ?? clips[0];
    const id = row[1];
    lastClip = row;
    const birds = new Map(illustrated);
    birds.delete(id);
    const options = shuffled([...birds.keys()]).slice(0, 2);
    birds.set(id, row[2]);
    const q = { row, answered: false, playing: false };
    round = q;
    for (const taxon of shuffled([id, ...options])) {
      const b = document.createElement("button");
      const label = document.createElement("span");
      label.textContent = birds.get(taxon);
      const credit = document.createElement("small");
      credit.textContent = guide[taxon].credit;
      b.append(photo(taxon), label, credit);
      b.disabled = true;
      b.onclick = () => {
        if (q !== round || q.answered || !q.heard) return;
        q.answered = true;
        for (const option of choices.children) option.disabled = true;
        const correct = taxon === id;
        b.classList.add(correct ? "right" : "wrong");
        q.answer.classList.add("right");
        const tip =
          guide[id].facts.find(([topic]) => topic === "Listen for")?.[1] ||
          guide[id].description;
        $("verdict").textContent =
          (correct ? "You got it! " : "BirdNET heard ") + row[2] + ". " + tip;
      };
      if (taxon === id) q.answer = b;
      choices.append(b);
    }
    hear.textContent = "Hear call";
    hear.disabled = false;
    $("verdict").textContent =
      "Listen to the recording and pick the bird that BirdNET matched.";
  }

  $("quiz").onclick = () => {
    sound.stop();
    nextRound();
    if (round) quiz.showModal();
  };
  $("closeQuiz").onclick = () => quiz.close();
  quiz.onclose = closeRound;
  $("nextRound").onclick = nextRound;
  hear.onclick = () => {
    const q = round;
    if (!q) return;
    if (q.playing) {
      sound.stop();
      return;
    }
    if (sound.busy) return;
    const currentRound = () => round === q && quiz.open && !document.hidden;
    sound.quiz(q.row, currentRound, (status) => {
      if (!currentRound()) return;
      q.playing = status === "playing";
      if (q.playing) {
        q.heard = true;
        if (!q.answered) {
          $("verdict").textContent = "Which bird did you hear?";
          for (const option of choices.children) option.disabled = false;
        }
      }
      hear.textContent = q.playing
        ? "Stop"
        : q.heard
          ? "Hear again"
          : "Hear call";
      if (status === "unavailable") {
        $("verdict").textContent =
          "That recording is unavailable. Try again or choose Next call.";
      }
    });
  };

  // The pulse means that a new microphone window arrived. It is not a
  // volume meter. Only a recent model result can turn it into a bird cue.
  const status = $("status"),
    badge = $("badge");
  let lastReading, refreshCue;
  function listening(data) {
    clearTimeout(refreshCue);
    if (!data || !status.classList.contains("live")) {
      delete status.dataset.cue;
      lastReading = undefined;
      return;
    }
    const now = Date.now() / 1000;
    const fresh = (t) =>
      Number.isInteger(t) && t <= data.at && t <= now + 3 && t > now - 10;
    const latest = data.events.at(-1);
    const matched = fresh(latest?.[0]);
    const possible =
      fresh(data.possible) && (!matched || data.possible > latest[0]);
    const checked = fresh(data.at);
    let cue = "listening";
    if (!checked) cue = "waiting";
    else if (data.playback === true) cue = "playback";
    else if (possible) cue = "possible";
    else if (matched) cue = "matched";
    const label = {
      waiting: "Checking mic…",
      playback: "Ignoring playback",
      possible: "Possible bird",
      matched: "Bird matched",
      listening: "Listening",
    }[cue];
    status.dataset.cue = cue;
    if (badge.textContent !== label) badge.textContent = label;
    if (
      checked &&
      cue !== "playback" &&
      lastReading !== data.at &&
      !matchMedia("(prefers-reduced-motion: reduce)").matches
    )
      status.animate(
        [
          { boxShadow: "0 0 0 0 #fff6c9aa" },
          { boxShadow: "0 0 0 0.48em #fff6c900" },
        ],
        900,
      );
    lastReading = data.at;
    if (!recent.size && !strip.hidden)
      flock.textContent =
        {
          possible: "Possible bird call · Waiting for a clearer match",
          waiting: "Waiting for the microphone",
          playback: "Listening resumes after the speaker goes quiet",
          listening: "Listening for a clear match",
        }[cue] || "";
    if (checked) {
      const until = possible ? data.possible : matched ? latest[0] : data.at;
      refreshCue = setTimeout(
        () => listening(data),
        Math.ceil((until + 10 - now) * 1000) + 1,
      );
    }
  }

  function render(events, picked, online) {
    const now = Date.now() / 1000;
    const before = current?.[1];
    history = !!picked;
    refreshGroups(events, now);
    clips = events.filter((row) => guide[row[1]] && sound.available(row));
    illustrated = new Map(
      events.filter((r) => guide[r[1]]).map((r) => [r[1], r[2]]),
    );
    $("quiz").hidden = !clips.length || illustrated.size < 3;
    if (round && (!sound.available(round.row) || $("quiz").hidden))
      quiz.close();
    strip.hidden = history || !online;
    $("recentBirds").disabled = !current;
    $("chorusCount").textContent = recent.size
      ? recent.size + " species"
      : "No IDs";
    $("recentBirds").lastElementChild.textContent = recent.size
      ? "Last 5 min ›"
      : "Last 5 min";
    $("cycle").hidden = recent.size < 2;
    $("cycle").textContent = held ? "Resume" : "Pause";
    $("cycle").setAttribute("aria-pressed", String(held));
    if (!current) {
      flock.replaceChildren();
      if (roster.open) roster.close();
      if (online) flock.textContent = "Listening for a clear match";
      if (online && !history) {
        const latest = events.at(-1)?.[1];
        sound.focus(
          events.findLast((r) => r[1] === latest && sound.available(r)),
        );
      }
      return;
    }
    if (history) return;
    if (!flock.children.length) flock.replaceChildren();
    list(flock, now);
    if (roster.open) list($("rosterList"), now);
    if (before !== current[1]) reveal();
    const id = current[1];
    const replay =
      !isBackground(current) &&
      events.findLast(
        (r) => r[0] > now - span && r[1] === id && sound.available(r),
      );
    sound.focus(replay);
    const n = recent.get(id).count;
    const clipHint =
      replay && replay[0] !== current[0]
        ? " · Replay " + clock.format(replay[0] * 1000)
        : "";
    return {
      row: current,
      fact,
      when:
        "Heard " +
        clock.format(current[0] * 1000) +
        " · " +
        relative(current[0], now),
      count: n + (n === 1 ? " match" : " matches") + " in 5 min" + clipHint,
    };
  }

  return {
    render,
    listening,
    get current() {
      return current;
    },
    get cycling() {
      return !!current && !history;
    },
    clear() {
      listening(null);
      recent.clear();
      current = null;
      lastClip = null;
      clips = [];
      quiz.close();
      closeRound();
      roster.close();
      $("rosterList").replaceChildren();
    },
  };
};
