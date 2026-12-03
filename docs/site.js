/* Download links. Works out the GitHub project from the address: https://<owner>.github.io/<repo>/
   Nothing here talks to the network; it only rewrites links on this page. */
(function () {
  var FILE = "RedactYourDocs-mac.zip";
  var DEFAULT_REPO = "redact-your-docs";
  var owner = "", repo = "";
  var meta = document.querySelector('meta[name="ryd-repo"]');
  var m = meta && meta.content.trim().match(/^([A-Za-z0-9-]+)\/([A-Za-z0-9._-]+)$/);
  if (m) {
    owner = m[1]; repo = m[2];
  } else {
    var host = location.hostname.toLowerCase();
    if (/\.github\.io$/.test(host)) {
      owner = host.split(".")[0];
      var seg = location.pathname.split("/").filter(Boolean)[0] || "";
      repo = seg && !/\.html?$/i.test(seg) ? decodeURIComponent(seg) : DEFAULT_REPO;
    }
  }
  if (!owner) return; // Elsewhere (a local copy, another host): links keep pointing at the #download explanation.
  var base = "https://github.com/" + owner + "/" + repo;
  var targets = {
    download: base + "/releases/latest/download/" + FILE,
    releases: base + "/releases/latest",
    source: base
  };
  var links = document.querySelectorAll("[data-link]");
  for (var i = 0; i < links.length; i++) {
    var url = targets[links[i].getAttribute("data-link")];
    if (url) links[i].href = url;
  }
  document.documentElement.classList.add("has-repo");
})();

/* Motion: nav pill, reveals, background videos, the pinned redacting statement, the live-redacting sheet.
   No network, no libraries. Everything degrades to a complete static page without JS or with reduced motion. */
(function () {
  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var clamp = function (v, a, b) { return Math.max(a, Math.min(b, v)); };

  // 1. Nav: a black pill that slides to the hovered/focused link
  var nav = document.querySelector(".nav");
  if (nav && !reduce) {
    var ind = document.createElement("span");
    ind.className = "nav-ind"; ind.setAttribute("aria-hidden", "true");
    nav.insertBefore(ind, nav.firstChild);
    var links = nav.querySelectorAll("a");
    var current = nav.querySelector('a[aria-current="page"]');
    var moveTo = function (a) {
      for (var i = 0; i < links.length; i++) links[i].classList.toggle("is-on", links[i] === a);
      if (!a) { nav.classList.remove("has-ind"); return; }
      ind.style.width = a.offsetWidth + "px";
      ind.style.transform = "translateX(" + a.offsetLeft + "px)";
      nav.classList.add("has-ind");
    };
    for (var j = 0; j < links.length; j++) {
      links[j].addEventListener("mouseenter", function () { moveTo(this); });
      links[j].addEventListener("focus", function () { moveTo(this); });
    }
    nav.addEventListener("mouseleave", function () { moveTo(current); });
    nav.addEventListener("focusout", function (e) { if (!nav.contains(e.relatedTarget)) moveTo(current); });
    if (current) setTimeout(function () { moveTo(current); }, 0);
  }

  // 2. Reveal on scroll (+ the hero headline on load). Fail-safe: never leave content hidden.
  var hero = document.querySelector(".hero");
  if (hero) setTimeout(function () { hero.classList.add("is-in"); }, 30);
  var rv = document.querySelectorAll(".rv");
  var showAll = function () { rv.forEach(function (el) { el.classList.add("is-in"); }); };
  if ("IntersectionObserver" in window && !reduce) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("is-in"); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -8% 0px", threshold: .06 });
    rv.forEach(function (el) { io.observe(el); });
    window.addEventListener("beforeprint", showAll);
  } else { showAll(); }

  // 3. Background videos: local files, muted loops, paused when off-screen, never under reduced motion
  document.querySelectorAll("video[data-src]").forEach(function (v) {
    if (reduce) return; // the poster stays as a still
    v.muted = true; v.playsInline = true; v.src = v.getAttribute("data-src");
    var ready = function () { v.classList.add("is-ready"); };
    v.addEventListener("loadeddata", ready, { once: true });
    var play = function () { var p = v.play(); if (p && p.catch) p.catch(function () {}); };
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (es) { es[0].isIntersecting ? play() : v.pause(); }).observe(v);
    } else { play(); }
  });

  // 4. Statement: split into words (personal details stay whole)
  var say = document.querySelector("[data-say]");
  var units = [];
  if (say) {
    (function wrap(node) {
      Array.prototype.slice.call(node.childNodes).forEach(function (n) {
        if (n.nodeType === 3) {
          var frag = document.createDocumentFragment();
          n.textContent.split(/(\s+)/).forEach(function (part) {
            if (!part) return;
            if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); return; }
            var w = document.createElement("span"); w.className = "w"; w.textContent = part;
            frag.appendChild(w); units.push(w);
          });
          node.replaceChild(frag, n);
        } else if (n.nodeType === 1 && n.classList.contains("pii")) { n.classList.add("w"); units.push(n); }
        else if (n.nodeType === 1) { wrap(n); }
      });
    })(say);
  }
  var piiUnits = units.filter(function (u) { return u.classList.contains("pii"); });
  var counter = document.querySelector("[data-count]");
  var stageEl = document.querySelector(".statement .stage");

  // 5. Sheet: each value is shown real, highlighted, barred, then swapped for its placeholder
  var sheet = document.querySelector("[data-sheet]");
  var swaps = sheet ? Array.prototype.slice.call(sheet.querySelectorAll(".swap")) : [];
  var sheetLabel = sheet ? sheet.querySelector("[data-sheet-label]") : null;
  swaps.forEach(function (sw) {
    var r = document.createElement("span"); r.className = "rv-real"; r.setAttribute("aria-hidden", "true");
    r.textContent = sw.getAttribute("data-real"); sw.insertBefore(r, sw.firstChild);
  });

  if (reduce) {
    units.forEach(function (u) { u.classList.add("on"); if (u.classList.contains("pii")) u.classList.add("red"); });
    swaps.forEach(function (sw) { sw.classList.add("s3"); });
    if (counter) counter.textContent = piiUnits.length + " / " + piiUnits.length;
    return;
  }

  var heroMedia = document.querySelector(".hero-media");
  var demoFig = document.querySelector(".demo-fig");
  var statement = say ? say.closest("section") : null;
  var ticking = false;
  function frame() {
    ticking = false;
    var vh = window.innerHeight, y = window.scrollY;
    // hero parallax (only while the hero is on screen)
    if (hero && y < hero.offsetHeight + vh) {
      if (heroMedia) heroMedia.style.setProperty("--hy", (y * 0.12).toFixed(1) + "px");
      if (demoFig && window.innerWidth >= 1024) demoFig.style.setProperty("--fy", (y * -0.06).toFixed(1) + "px");
    }
    // pinned statement: progress through its runway
    if (statement) {
      var r = statement.getBoundingClientRect();
      var run = Math.max(1, r.height - vh);
      var p = clamp(-r.top / run, 0, 1);
      if (statement.classList.contains("pin") && r.height <= vh * 1.05) { // not pinned (e.g. reduced space): fall back to position
        p = clamp((vh * .85 - r.top) / (vh * .85 + r.height * .3), 0, 1);
      }
      var q = clamp((p - .04) / .78, 0, 1);
      var n = Math.round(q * units.length), done = 0;
      for (var i = 0; i < units.length; i++) {
        units[i].classList.toggle("on", i < n);
        if (units[i].classList.contains("pii")) { var red = i < n - 2; units[i].classList.toggle("red", red); if (red) done++; }
      }
      if (stageEl) { stageEl.style.setProperty("--sp", q.toFixed(3)); stageEl.style.setProperty("--ws", (1.15 - q * .15).toFixed(3)); }
      if (counter) counter.textContent = done + " / " + piiUnits.length;
    }
    // sheet: driven by its position in the viewport
    if (sheet && swaps.length) {
      var sr = sheet.getBoundingClientRect();
      var sp = clamp((vh * .82 - sr.top) / (vh * .55), 0, 1);
      var k = 0;
      swaps.forEach(function (sw, idx) {
        var t = sp * swaps.length - idx;
        sw.classList.toggle("s1", t > .12 && t <= .45);
        sw.classList.toggle("s2", t > .45 && t <= .78);
        sw.classList.toggle("s3", t > .78);
        if (t > .78) k++;
      });
      if (sheetLabel) sheetLabel.textContent = k >= swaps.length ? "Cleaned" : (k === 0 && sp === 0 ? "Not yet cleaned" : "Redacting " + k + " / " + swaps.length);
    }
  }
  function onScroll() { if (!ticking) { ticking = true; requestAnimationFrame(frame); } }
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);
  window.addEventListener("beforeprint", function () { swaps.forEach(function (sw) { sw.className = "swap s3"; }); units.forEach(function (u) { u.classList.add("on"); }); });
  frame();
})();
