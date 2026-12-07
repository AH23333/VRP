/* VRP product page interactions: scroll reveal, counters, terminal loop, copy, glow. */
(function () {
  "use strict";

  var prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- nav scroll state ---------- */
  var nav = document.getElementById("nav");
  var onScroll = function () {
    nav.classList.toggle("scrolled", window.scrollY > 24);
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* ---------- scroll reveal (staggered by grid position) ---------- */
  var revealEls = Array.prototype.slice.call(document.querySelectorAll(".reveal"));
  revealEls.forEach(function (el, i) {
    el.style.setProperty("--rd", (i % 4) * 0.07 + "s");
  });
  if ("IntersectionObserver" in window && !prefersReduced) {
    var io = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            entry.target.classList.add("in");
            io.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -40px 0px" }
    );
    revealEls.forEach(function (el) { io.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("in"); });
  }
  /* fallback: force-reveal on-screen elements if IO never notifies */
  setTimeout(function () {
    var vh = window.innerHeight || 800;
    revealEls.forEach(function (el) {
      if (el.classList.contains("in")) return;
      var r = el.getBoundingClientRect();
      if (r.top < vh && r.bottom > 0) el.classList.add("in");
    });
  }, 2400);

  /* ---------- animated counters ---------- */
  var fmt = function (n) {
    return n.toLocaleString("en-US");
  };
  var animateCount = function (el) {
    if (el.getAttribute("data-started") === "1") return;
    el.setAttribute("data-started", "1");
    var target = parseInt(el.getAttribute("data-count"), 10) || 0;
    if (prefersReduced) { el.textContent = fmt(target); return; }
    var dur = 1400;
    var t0 = null;
    var tick = function () {
      if (t0 === null) t0 = Date.now();
      var p = Math.min((Date.now() - t0) / dur, 1);
      var eased = 1 - Math.pow(1 - p, 3); /* ease-out cubic */
      el.textContent = fmt(Math.round(target * eased));
      if (p < 1) setTimeout(tick, 32);
    };
    tick();
  };
  var statEls = Array.prototype.slice.call(document.querySelectorAll(".stat-n"));
  if ("IntersectionObserver" in window) {
    var sio = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            animateCount(entry.target);
            sio.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.5 }
    );
    statEls.forEach(function (el) { sio.observe(el); });
  } else {
    statEls.forEach(animateCount);
  }
  /* fallback: engines where IO never notifies (headless snapshots, stale crawlers) */
  setTimeout(function () {
    statEls.forEach(function (el) {
      if (el.getAttribute("data-started") !== "1") animateCount(el);
    });
  }, 2200);

  /* ---------- copy pip install ---------- */
  var hookCopy = function (btnId) {
    var btn = document.getElementById(btnId);
    if (!btn) return;
    btn.addEventListener("click", function () {
      var done = function () {
        btn.classList.add("copied");
        var label = btn.querySelector(".btn-copy");
        var prev = label ? label.textContent : "";
        if (label) label.textContent = "copied!";
        setTimeout(function () {
          btn.classList.remove("copied");
          if (label) label.textContent = prev;
        }, 1600);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText("pip install vrp").then(done, done);
      } else { done(); }
    });
  };
  hookCopy("pip-btn");
  hookCopy("pip-btn-2");

  /* ---------- card glow follows cursor ---------- */
  if (window.matchMedia("(hover: hover)").matches) {
    Array.prototype.forEach.call(document.querySelectorAll(".card"), function (card) {
      card.addEventListener("pointermove", function (e) {
        var r = card.getBoundingClientRect();
        card.style.setProperty("--mx", ((e.clientX - r.left) / r.width) * 100 + "%");
        card.style.setProperty("--my", ((e.clientY - r.top) / r.height) * 100 + "%");
      });
    });
  }

  /* ---------- terminal typing loop ---------- */
  var term = document.getElementById("terminal");
  if (!term) return;

  var LINES = [
    { type: "cmd", text: "vrp run ./repo" },
    { type: "out", html: '  S0 precheck : <span class="t-ok">ok</span> <span class="t-dim">· 18.3s</span>' },
    { type: "out", html: '  S1 index    : <span class="t-ok">ok</span> <span class="t-dim">· cached, incremental</span>' },
    { type: "out", html: '  S1.5 etl    : <span class="t-ok">ok</span> <span class="t-dim">·</span> <span class="t-hi">9,817 symbols</span>' },
    { type: "out", html: '  S1 xcheck   : <span class="t-ok">ok</span> <span class="t-dim">·</span> <span class="t-hi">6,204</span> <span class="t-dim">ledger rows</span>' },
    { type: "out", html: '  report      : <span class="t-hi">1,087 chain pages</span> <span class="t-dim">· fusion · tour</span>' },
    { type: "out", html: '  visualcheck : <span class="t-ok">identical</span> <span class="t-dim">· 8/8 screenshots</span>' },
    { type: "done", html: '<span class="t-done">== done ==</span> <span class="t-dim">396.1s ·</span> <span class="t-hi">7,487 findings</span> <span class="t-dim">in facts.db</span>' }
  ];

  var TYPE_MS = 55;
  var OUT_MS = 260;
  var HOLD_MS = 4200;

  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };

  var runLoop = function () {
    term.textContent = "";
    var i = 0;

    var typeCmd = function () {
      var line = LINES[0];
      var el = document.createElement("span");
      el.className = "t-line t-cmd";
      el.innerHTML = '<span class="t-prompt">$</span><span class="t-type"></span><span class="t-caret"></span>';
      term.appendChild(el);
      var target = el.querySelector(".t-type");
      var caret = el.querySelector(".t-caret");
      var ci = 0;
      var typer = function () {
        if (prefersReduced) { target.textContent = line.text; finishOut(); return; }
        if (ci < line.text.length) {
          target.textContent += line.text.charAt(ci);
          ci += 1;
          setTimeout(typer, TYPE_MS);
        } else {
          sleep(420).then(function () { caret.remove(); printOut(1); });
        }
      };
      typer();
    };

    var printOut = function (idx) {
      if (idx >= LINES.length) {
        sleep(HOLD_MS).then(runLoop);
        return;
      }
      var line = LINES[idx];
      var el = document.createElement("span");
      el.className = "t-line " + (line.type === "done" ? "t-out" : "t-out");
      el.innerHTML = line.html;
      term.appendChild(el);
      term.scrollTop = term.scrollHeight;
      sleep(line.type === "done" ? 100 : OUT_MS).then(function () { printOut(idx + 1); });
    };

    typeCmd();
  };

  var termStarted = false;
  var startTerm = function () {
    if (termStarted) return;
    termStarted = true;
    runLoop();
  };
  if ("IntersectionObserver" in window && !prefersReduced) {
    var tio = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            tio.disconnect();
            startTerm();
          }
        });
      },
      { threshold: 0.3 }
    );
    tio.observe(term);
  } else {
    startTerm();
  }
  setTimeout(startTerm, 2600);
})();
