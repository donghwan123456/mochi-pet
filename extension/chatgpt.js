// chatgpt.com: 메시지 요소에 data-message-author-role 속성이 있음. 사이드바 대화 링크는 /c/<id>
(function () {
  function collect() {
    const out = [];
    document.querySelectorAll("[data-message-author-role]").forEach(el => {
      const role = el.getAttribute("data-message-author-role") === "user" ? "user" : "assistant";
      const text = (el.innerText || "").trim();
      if (text) out.push({ role, text });
    });
    return out;
  }
  function listConversations() {
    const seen = new Set(), out = [];
    document.querySelectorAll('a[href^="/c/"]').forEach(a => {
      const href = a.getAttribute("href").split("?")[0];
      if (!seen.has(href)) { seen.add(href); out.push({ id: href, url: location.origin + href, title: (a.innerText || "").trim().slice(0, 80) }); }
    });
    return out.slice(0, 30);
  }
  const start = () => window.__petSync && window.__petSync("chatgpt", collect, listConversations);
  if (window.__petSync) start(); else setTimeout(start, 500);
})();
