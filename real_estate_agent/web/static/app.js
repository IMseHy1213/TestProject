// 예시 문장 버튼 -> 검색창 채우기
document.querySelectorAll("[data-fill]").forEach(function (btn) {
  btn.addEventListener("click", function () {
    var q = document.getElementById("q");
    if (!q) return;
    q.value = btn.getAttribute("data-fill");
    q.focus();
  });
});

// 추천 설명은 화면을 먼저 보여준 뒤 불러옴 (AI 설명은 몇 초 걸릴 수 있음)
var explain = document.getElementById("explain");
if (explain) {
  fetch(explain.getAttribute("data-url"), { credentials: "same-origin" })
    .then(function (r) { return r.ok ? r.json() : { text: "" }; })
    .then(function (d) {
      if (d.text) {
        explain.textContent = "💬 " + d.text;
        if (d.learned) {  // 손님 반응을 배워 설명에 반영했음을 표시
          var tag = document.createElement("small");
          tag.className = "learned-tag";
          tag.textContent = "🧠 앞서 남기신 반응 " + d.learned + "번을 배워 설명했습니다";
          explain.appendChild(document.createElement("br"));
          explain.appendChild(tag);
        }
      }
      else { explain.remove(); }
    })
    .catch(function () { explain.remove(); });
}

// 폴더째 올리기: 브라우저가 파일 이름만 보내는 경우를 대비해 '폴더/하위/파일' 경로를 함께 보냄
document.querySelectorAll("form.upload-form").forEach(function (f) {
  f.addEventListener("submit", function (ev) {
    var folder = f.querySelector('input[name="folder"]');
    var files = f.querySelector('input[name="files"]');
    var count = (folder ? folder.files.length : 0) + (files ? files.files.length : 0);
    if (!count) {
      ev.preventDefault();
      alert("올릴 엑셀 파일이나 폴더를 먼저 골라 주세요.");
      return;
    }
    f.querySelectorAll('input[name="folder_paths"]').forEach(function (x) { x.remove(); });
    if (folder) {
      Array.prototype.forEach.call(folder.files, function (file) {
        var h = document.createElement("input");
        h.type = "hidden"; h.name = "folder_paths"; h.value = file.webkitRelativePath || file.name;
        f.appendChild(h);
      });
    }
  });
});

// AI 상담: 답을 만드는 과정을 실시간으로 (Server-Sent Events 를 fetch 로 읽음). 실패하면 보통 방식으로 전송.
var STEP_LABEL = { memory: "🧠 기억", fallback: "⚙️ 전환", guard: "🛡 안전장치", resume: "↩ 이어서", answer: "💬 답변", remote: "🌐 A2A" };
document.querySelectorAll("form.js-stream").forEach(function (f) {
  f.addEventListener("submit", function (ev) {
    if (f.dataset.plain === "1" || !window.fetch || !window.TextDecoder) return;
    ev.preventDefault();
    var data = new FormData(f);
    if (f.dataset.resume === "1") data.append("resume", "1");
    var live = document.getElementById("live");
    var steps = document.getElementById("live-steps");
    var status = document.getElementById("live-status");
    var q = data.get("q") || "(이어서 답하는 중)";
    document.getElementById("live-q").textContent = q;
    steps.innerHTML = "";
    live.hidden = false;
    live.scrollIntoView({ block: "end" });
    f.querySelectorAll("button").forEach(function (b) { b.disabled = true; });
    var running = {};  // 실행 중인 도구 (멀티 Agent 는 총괄의 '맡기기' 안에서 다른 Agent 의 도구가 돎)

    function show(ev) {
      if (ev.type === "thinking") { status.textContent = "AI가 다음 행동을 고르는 중… (" + ev.n + "단계)"; }
      if (ev.type === "tool_start") {
        var r = document.createElement("li");
        r.className = "running";
        r.textContent = (ev.agent ? "[" + ev.agent + "] " : "") + "🔧 " + ev.tool + " 실행 중";
        running[(ev.agent || "") + ev.tool] = r;
        steps.appendChild(r);
      }
      if (ev.type === "step") {
        var s = ev.step, key = (s.agent || "") + s.tool;
        var li = (s.kind === "tool" && running[key]) ? running[key] : document.createElement("li");
        li.className = s.ok === false ? "is-error" : "";
        li.textContent = (s.agent ? "[" + s.agent + "] " : "") +
          (s.kind === "tool" ? "🔧 " + s.tool + " → " : (STEP_LABEL[s.kind] || s.kind) + " · ") + s.summary +
          (s.ms ? " (" + s.ms + "ms)" : "");
        if (!li.parentNode) steps.appendChild(li);
        delete running[key];
      }
      if (ev.type === "done" || ev.type === "saved") { status.textContent = "답변 정리 완료 — 화면을 새로 그립니다…"; }
      if (ev.type === "error") { showRetry(ev.message); }
    }

    // 서버·통신 장애로 못 찾음: 이유 + [다시 찾으시겠습니까?] (같은 질문을 다시, 저장된 단계가 있으면 거기부터)
    function showRetry(message) {
      status.textContent = message;
      status.classList.remove("muted");
      status.classList.add("is-error");
      f.querySelectorAll("button").forEach(function (b) { b.disabled = false; });
      var old = live.querySelector(".retry-btn");
      if (old) old.remove();
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn primary retry-btn";
      btn.textContent = "다시 찾으시겠습니까?";
      btn.addEventListener("click", function () {
        var box = f.querySelector('input[name="q"]'), asked = data.get("q");
        if (box && !box.value && asked) box.value = asked;
        if (!f.querySelector('input[name="retry"]')) {
          var h = document.createElement("input");
          h.type = "hidden"; h.name = "retry"; h.value = "1";
          f.appendChild(h);
        }
        btn.remove();
        if (f.requestSubmit) f.requestSubmit(); else f.dispatchEvent(new Event("submit", { cancelable: true }));
      });
      status.parentNode.insertBefore(btn, status.nextSibling);
    }

    fetch(f.dataset.stream, { method: "POST", body: data, credentials: "same-origin",
                              headers: { "X-CSRF-Token": data.get("csrf") || "" } })
      .then(function (r) {
        if (r.status >= 500) throw new Error("server");
        if (!r.ok || !r.body) throw new Error("stream");
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = "", failed = false;
        function pump() {
          return reader.read().then(function (res) {
            if (res.done) {
              if (!failed) {  // 같은 주소에 #last 만 붙이면 새로 그려지지 않으므로 주소를 바꿔 다시 불러옴
                var parts = f.dataset.done.split("#");
                window.location.href = parts[0] + (parts[0].indexOf("?") < 0 ? "?" : "&") + "t=" + Date.now() +
                  (parts[1] ? "#" + parts[1] : "");
              }
              else f.querySelectorAll("button").forEach(function (b) { b.disabled = false; });
              return;
            }
            buf += dec.decode(res.value, { stream: true });
            var parts = buf.split("\n\n");
            buf = parts.pop();
            parts.forEach(function (chunk) {
              var line = chunk.split("\n").filter(function (l) { return l.indexOf("data: ") === 0; })[0];
              if (!line) return;
              var ev = JSON.parse(line.slice(6));
              if (ev.type === "error") failed = true;
              show(ev);
            });
            return pump();
          });
        }
        return pump();
      })
      .catch(function (err) {
        if (err && err.message === "stream") { f.dataset.plain = "1"; f.submit(); return; }  // 스트리밍을 못 쓰는 브라우저
        showRetry(err && err.message === "server"
          ? "서버에 일시적인 문제가 생겼습니다. 그래서 매물을 찾지 못했습니다."
          : "사무실 PC(서버)와의 통신이 끊겼습니다. 와이파이 연결이나 사무실 PC가 켜져 있는지 확인해 주세요. 그래서 매물을 찾지 못했습니다.");
      });
  });
});

// 버튼 두 번 눌림 방지
// 누른 버튼의 이름·값(예: op=done '처리 완료')은 버튼을 막기 전에 숨은 칸으로 옮겨 둠
// (막힌 버튼의 값은 서버로 가지 않아, 버튼이 여러 개인 폼에서 어떤 버튼을 눌렀는지 모르게 되던 문제)
document.querySelectorAll("form").forEach(function (f) {
  f.addEventListener("submit", function (ev) {
    if (ev.defaultPrevented) return;
    var b = ev.submitter;
    if (b && b.name && !f.querySelector('input[type=hidden][data-submitter][name="' + b.name + '"]')) {
      var h = document.createElement("input");
      h.type = "hidden"; h.name = b.name; h.value = b.value; h.setAttribute("data-submitter", "1");
      f.appendChild(h);
    }
    f.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
  });
});


// 관리자 매물 입력: 매물 종류(토지/공장)·거래 방식에 따라 공장 칸, 매매가, 보증금·월세 칸을 보이거나 숨김
(function () {
  var kind = document.querySelector("[data-kind-select]");
  if (!kind) return;
  var deal = document.querySelector("[data-deal-select]");
  function show(sel, on) {
    document.querySelectorAll(sel).forEach(function (el) { el.hidden = !on; });
  }
  function update() {
    var factory = kind.value === "공장";
    var d = factory && deal ? deal.value : "매매";
    show("[data-factory-only]", factory);
    show("[data-sale-only]", d !== "임대");
    show("[data-lease-only]", factory && d.indexOf("임대") >= 0);
  }
  kind.addEventListener("change", update);
  if (deal) deal.addEventListener("change", update);
  update();
})();

// data-confirm 이 있는 버튼: 누르기 전에 한 번 더 확인 (예: 접수 내용 지우기)
document.querySelectorAll("button[data-confirm]").forEach(function (btn) {
  btn.addEventListener("click", function (ev) {
    if (!window.confirm(btn.getAttribute("data-confirm"))) ev.preventDefault();
  });
});

// AI 상담: '혹시 마음에 드시는 매물이 없으신가요? ▶' -> 매물 접수 폼으로 이동, 잠깐 강조, 이름 칸에 커서,
// 문의 사항이 비어 있으면 방금 찾던 조건을 넣어 둠 (손님이 다시 쓰지 않아도 되게)
document.querySelectorAll("a.no-match-btn").forEach(function (a) {
  a.addEventListener("click", function (ev) {
    var box = document.getElementById("inquiry");
    if (!box) return;
    ev.preventDefault();
    var pop = box.closest(".inquiry-pop");  // 숨겨 둔 접수 폼이면 펼침
    if (pop) pop.classList.add("open");
    box.scrollIntoView({ behavior: "smooth", block: "start" });
    if (history.replaceState) history.replaceState(null, "", "#inquiry");
    box.classList.remove("flash"); void box.offsetWidth; box.classList.add("flash");
    var seek = box.querySelector('input[name=purpose][value="찾아요"]');
    if (seek && !box.querySelector("input[name=purpose]:checked")) seek.checked = true;
    var msg = box.querySelector("textarea[name=message]");
    var q = a.getAttribute("data-inquiry-from") || "";
    if (msg && !msg.value.trim() && q) msg.value = "AI 상담에서 찾던 조건: " + q + "\n";
    var name = box.querySelector("input[name=name]");
    if (name) setTimeout(function () { name.focus({ preventScroll: true }); }, 350);
  });
});

// 📱 휴대폰: [링크 공유하기] -> 휴대폰 공유 창(카톡·문자 등), 안 되면 링크 복사
document.querySelectorAll(".share-link").forEach(function (b) {
  b.addEventListener("click", function () {
    var url = b.getAttribute("data-share-url"), title = b.getAttribute("data-share-title") || document.title;
    var done = b.parentNode.querySelector(".share-done");
    if (navigator.share) { navigator.share({ title: title, url: url }).catch(function () {}); return; }
    var show = function () { if (done) done.hidden = false; };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(show, function () { window.prompt("이 링크를 복사하세요", url); });
    else window.prompt("이 링크를 복사하세요", url);
  });
});

// 새로고침: 주소에 #inquiry 가 남아 있어도 접수 폼은 접힌 처음 화면으로 ('승산공인중개사무소' 를 누른 것처럼).
// 방금 접수해서 결과를 보여 줄 때(서버가 펼쳐 둠)만 그 자리 그대로.
(function () {
  if (location.hash !== "#inquiry") return;
  var box = document.getElementById("inquiry"), pop = box && box.closest(".inquiry-pop");
  if (!pop || pop.classList.contains("open")) return;
  if (history.replaceState) history.replaceState(null, "", location.pathname + location.search);
  window.scrollTo(0, 0);
})();

// 위쪽 '📝 매물 접수' 버튼: 숨겨 둔 접수 폼(검색 결과·AI 상담 화면)을 펼치고 그리로 이동
document.querySelectorAll('a[href="#inquiry"]:not(.no-match-btn)').forEach(function (a) {
  a.addEventListener("click", function () {
    var box = document.getElementById("inquiry"), pop = box && box.closest(".inquiry-pop");
    if (pop) pop.classList.add("open");
  });
});

// 매물 상세: 사진 넘겨 보기 (‹ › 버튼, 작은 사진 누르기, 키보드 ← →)
(function () {
  var main = document.getElementById("viewer-main");
  var thumbs = Array.prototype.slice.call(document.querySelectorAll(".viewer-thumbs a"));
  if (!main || thumbs.length < 2) return;
  var n = document.getElementById("viewer-n"), cur = 0;
  function show(i) {
    cur = (i + thumbs.length) % thumbs.length;
    main.src = thumbs[cur].getAttribute("data-big");
    main.alt = main.alt.replace(/\d+$/, String(cur + 1));
    thumbs.forEach(function (t, k) { t.classList.toggle("on", k === cur); });
    if (n) n.textContent = String(cur + 1);
  }
  thumbs.forEach(function (t, k) { t.addEventListener("click", function (ev) { ev.preventDefault(); show(k); }); });
  var prev = document.querySelector(".viewer-btn.prev"), next = document.querySelector(".viewer-btn.next");
  if (prev) prev.addEventListener("click", function () { show(cur - 1); });
  if (next) next.addEventListener("click", function () { show(cur + 1); });
  document.addEventListener("keydown", function (ev) {
    if (ev.target.closest && ev.target.closest("input, textarea, select")) return;
    if (ev.key === "ArrowLeft") show(cur - 1);
    if (ev.key === "ArrowRight") show(cur + 1);
  });
})();

// 업데이트 뒤 프로그램이 다시 켜지면 화면을 새로 엶
(function () {
  var box = document.getElementById("restart-wait");
  if (!box) return;
  var next = box.getAttribute("data-next"), wentDown = false, tries = 0;
  function ping() {
    tries += 1;
    fetch(next, { cache: "no-store" }).then(function (r) {
      if (r.ok && (wentDown || tries > 6)) { location.href = next; return; }
      setTimeout(ping, 1500);
    }).catch(function () { wentDown = true; setTimeout(ping, 1500); });
  }
  setTimeout(ping, 2500);
})();
