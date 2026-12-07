/* VRP site interactions: facts constellation, cursor spotlight, scroll progress,
   char reveal, scroll reveal, counters, terminal typing + 3D tilt, magnetic
   buttons, card glow, copy. Headless-safe: every animation has a synchronous
   first paint and a setTimeout/IO fallback so crawlers and snapshots see content. */
(function () {
  "use strict";

  var prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var canHover = window.matchMedia("(hover: hover)").matches;

  /* ---------- nav state + scroll progress ---------- */
  var nav = document.getElementById("nav");
  var progressBar = document.getElementById("progressBar");
  var onScroll = function () {
    if (nav) nav.classList.toggle("scrolled", window.scrollY > 24);
    if (progressBar) {
      var doc = document.documentElement;
      var max = doc.scrollHeight - window.innerHeight;
      var p = max > 0 ? Math.min(window.scrollY / max, 1) : 0;
      progressBar.style.width = (p * 100).toFixed(2) + "%";
    }
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });
  onScroll();

  /* ---------- cursor spotlight ---------- */
  var spotlight = document.getElementById("spotlight");
  if (spotlight && canHover && !prefersReduced) {
    window.addEventListener("pointermove", function (e) {
      spotlight.style.transform = "translate(" + e.clientX + "px, " + e.clientY + "px)";
      spotlight.classList.add("on");
    }, { passive: true });
  }

  /* ---------- facts constellation canvas ---------- */
  var initConstellation = function () {
    var canvas = document.getElementById("facts");
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext("2d");
    if (!ctx) return;

    var W = 0;
    var H = 0;
    var nodes = [];
    var mouse = { x: -9999, y: -9999 };
    var LINK = 130;
    var MOUSE_R = 170;

    var seed = function () {
      var area = W * H;
      var count = Math.min(Math.max(Math.round(area / 22000), 18), 110);
      nodes = [];
      for (var i = 0; i < count; i++) {
        nodes.push({
          x: Math.random() * W,
          y: Math.random() * H,
          vx: (Math.random() - 0.5) * 0.24,
          vy: (Math.random() - 0.5) * 0.24,
          r: Math.random() * 1.3 + 0.7
        });
      }
    };

    var draw = function () {
      ctx.clearRect(0, 0, W, H);
      var i, j, a, b, dx, dy, d, alpha;
      for (i = 0; i < nodes.length; i++) {
        a = nodes[i];
        for (j = i + 1; j < nodes.length; j++) {
          b = nodes[j];
          dx = a.x - b.x;
          dy = a.y - b.y;
          d = Math.sqrt(dx * dx + dy * dy);
          if (d < LINK) {
            alpha = 0.10 * (1 - d / LINK);
            ctx.strokeStyle = "rgba(240, 138, 75, " + alpha.toFixed(3) + ")";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }
      }
      ctx.fillStyle = "rgba(236, 225, 205, 0.42)";
      for (i = 0; i < nodes.length; i++) {
        a = nodes[i];
        ctx.beginPath();
        ctx.arc(a.x, a.y, a.r, 0, 6.2832);
        ctx.fill();
      }
    };

    var resize = function () {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      W = canvas.clientWidth || window.innerWidth;
      H = canvas.clientHeight || window.innerHeight;
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seed();
      draw();
    };

    var step = function () {
      for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        var dx = n.x - mouse.x;
        var dy = n.y - mouse.y;
        var d2 = dx * dx + dy * dy;
        if (d2 < MOUSE_R * MOUSE_R && d2 > 1) {
          var d = Math.sqrt(d2);
          var f = (1 - d / MOUSE_R) * 0.5;
          n.x += (dx / d) * f;
          n.y += (dy / d) * f;
        }
        n.x += n.vx;
        n.y += n.vy;
        if (n.x < -30) n.x = W + 30;
        else if (n.x > W + 30) n.x = -30;
        if (n.y < -30) n.y = H + 30;
        else if (n.y > H + 30) n.y = -30;
      }
      draw();
    };

    resize();
    window.addEventListener("resize", resize, { passive: true });
    if (canHover) {
      window.addEventListener("pointermove", function (e) {
        mouse.x = e.clientX;
        mouse.y = e.clientY;
      }, { passive: true });
    }
    if (!prefersReduced && window.requestAnimationFrame) {
      var loop = function () {
        step();
        window.requestAnimationFrame(loop);
      };
      window.requestAnimationFrame(loop);
    }
  };
  initConstellation();

  /* ---------- split display titles into staggered chars ---------- */
  var splitTitle = function (el) {
    if (!el || el.getAttribute("data-split") === "1") return;
    el.setAttribute("data-split", "1");
    var ci = 0;
    var processNodes = function (parent) {
      var children = Array.prototype.slice.call(parent.childNodes);
      children.forEach(function (node) {
        if (node.nodeType === 3) {
          var frag = document.createDocumentFragment();
          var text = node.nodeValue || "";
          for (var i = 0; i < text.length; i++) {
            var ch = text.charAt(i);
            if (ch === " " || ch === "\n" || ch === "\t" || ch === "\r") {
              frag.appendChild(document.createTextNode(ch));
            } else {
              var span = document.createElement("span");
              span.className = "char";
              span.style.setProperty("--ci", String(ci));
              span.textContent = ch;
              ci += 1;
              frag.appendChild(span);
            }
          }
          parent.replaceChild(frag, node);
        } else if (node.nodeType === 1 && node.tagName !== "BR") {
          processNodes(node);
        }
      });
    };
    processNodes(el);
  };
  var revealTitle = function (t) {
    if (!t) return;
    splitTitle(t);
    var show = function () { t.classList.add("in"); };
    setTimeout(show, 60);
    setTimeout(show, 1500);
  };
  revealTitle(document.getElementById("heroTitle"));
  revealTitle(document.querySelector(".page-title"));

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
      var eased = 1 - Math.pow(1 - p, 3);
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
      if (btn.classList.contains("copied")) return;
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
  if (canHover) {
    Array.prototype.forEach.call(document.querySelectorAll(".card, .loop-step, .cmd-card"), function (card) {
      card.addEventListener("pointermove", function (e) {
        var r = card.getBoundingClientRect();
        card.style.setProperty("--mx", ((e.clientX - r.left) / r.width) * 100 + "%");
        card.style.setProperty("--my", ((e.clientY - r.top) / r.height) * 100 + "%");
      });
    });
  }

  /* ---------- terminal 3D tilt ---------- */
  var term3d = document.getElementById("term3d");
  if (term3d && canHover && !prefersReduced) {
    var termCard = term3d.querySelector(".terminal");
    if (termCard) {
      term3d.addEventListener("pointermove", function (e) {
        var r = term3d.getBoundingClientRect();
        var px = (e.clientX - r.left) / r.width - 0.5;
        var py = (e.clientY - r.top) / r.height - 0.5;
        termCard.style.setProperty("--ry", (px * 8).toFixed(2) + "deg");
        termCard.style.setProperty("--rx", (-py * 8).toFixed(2) + "deg");
      });
      term3d.addEventListener("pointerleave", function () {
        termCard.style.setProperty("--rx", "0deg");
        termCard.style.setProperty("--ry", "0deg");
      });
    }
  }

  /* ---------- magnetic buttons ---------- */
  if (canHover && !prefersReduced) {
    Array.prototype.forEach.call(document.querySelectorAll(".magnetic"), function (el) {
      el.addEventListener("pointermove", function (e) {
        var r = el.getBoundingClientRect();
        var dx = (e.clientX - r.left - r.width / 2) / (r.width / 2);
        var dy = (e.clientY - r.top - r.height / 2) / (r.height / 2);
        el.style.transform = "translate(" + (dx * 5).toFixed(1) + "px, " + (dy * 4).toFixed(1) + "px)";
      });
      el.addEventListener("pointerleave", function () {
        el.style.transform = "";
      });
    });
  }

  /* ---------- terminal typing loops ---------- */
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

  var TX_LINES = [
    { type: "cmd", text: "vrp transact ./repo tx.json --preview" },
    { type: "out", html: '  3 files · <span class="t-hi">+42 −17</span> <span class="t-dim">· gates: none · tree untouched</span>' },
    { type: "cmd", text: "vrp transact ./repo tx.json" },
    { type: "out", html: '  G0 preflight    <span class="t-ok">ok</span>' },
    { type: "out", html: '  G1 reindex      <span class="t-ok">ok</span> <span class="t-dim">· 0 parse errors</span>' },
    { type: "out", html: '  G2 static-check <span class="t-ok">ok</span> <span class="t-dim">· lint green · typecheck green</span>' },
    { type: "out", html: '  G3 test         <span class="t-ok">ok</span> <span class="t-dim">·</span> <span class="t-hi">2,933 passed</span> <span class="t-dim">· 2 skipped</span>' },
    { type: "out", html: '  G4 equivalence  <span class="t-ok">ok</span> <span class="t-dim">· 5/5 signals</span>' },
    { type: "out", html: '  G5 dead-code    <span class="t-ok">ok</span> <span class="t-dim">· not increased</span>' },
    { type: "done", html: '<span class="t-done">== verdict: PASS ==</span> <span class="t-dim">atomic commit · on the record</span>' }
  ];

  var mkTerminal = function (term, lines, holdMs) {
    var TYPE_MS = 55;
    var OUT_MS = 260;
    var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };

    var runLoop = function () {
      term.textContent = "";
      var typeCmd = function () {
        var line = lines[0];
        var el = document.createElement("span");
        el.className = "t-line t-cmd";
        el.innerHTML = '<span class="t-prompt">$</span><span class="t-type"></span><span class="t-caret"></span>';
        term.appendChild(el);
        var target = el.querySelector(".t-type");
        var caret = el.querySelector(".t-caret");
        var ci = 0;
        var typer = function () {
          if (ci < line.text.length) {
            target.textContent += line.text.charAt(ci);
            ci += 1;
            setTimeout(typer, TYPE_MS);
          } else {
            sleep(420).then(function () {
              if (caret.parentNode) caret.remove();
              printOut(1);
            });
          }
        };
        typer();
      };

      var printOut = function (idx) {
        if (idx >= lines.length) {
          sleep(holdMs).then(runLoop);
          return;
        }
        var line = lines[idx];
        var el = document.createElement("span");
        el.className = "t-line t-out";
        el.innerHTML = line.html;
        term.appendChild(el);
        term.scrollTop = term.scrollHeight;
        sleep(line.type === "done" ? 100 : OUT_MS).then(function () { printOut(idx + 1); });
      };

      typeCmd();
    };

    var started = false;
    var start = function () {
      if (started) return;
      started = true;
      runLoop();
    };
    if ("IntersectionObserver" in window) {
      var tio = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) {
              tio.disconnect();
              start();
            }
          });
        },
        { threshold: 0.3 }
      );
      tio.observe(term);
    } else {
      start();
    }
    setTimeout(start, 2600);
  };

  if (!prefersReduced) {
    var heroTerm = document.getElementById("terminal");
    if (heroTerm) mkTerminal(heroTerm, LINES, 4200);
    var txTerm = document.getElementById("tx-terminal");
    if (txTerm) mkTerminal(txTerm, TX_LINES, 5200);
  }
})();
