// claude.ai: 사용자 메시지는 data-testid="user-message", 답변은 .font-claude-message. 사이드바 링크는 /chat/<id>
(function () {
  function collect() {
    const out = [];
    const nodes = document.querySelectorAll('[data-testid="user-message"], .font-claude-message, [data-testid="assistant-message"]');
    nodes.forEach(el => {
      const isUser = el.getAttribute("data-testid") === "user-message";
      const text = (el.innerText || "").trim();
      if (text) out.push({ role: isUser ? "user" : "assistant", text });
    });
    return out;
  }
  function listConversations() {
    const seen = new Set(), out = [];
    document.querySelectorAll('a[href^="/chat/"]').forEach(a => {
      const href = a.getAttribute("href").split("?")[0];
      if (!seen.has(href)) { seen.add(href); out.push({ id: href, url: location.origin + href, title: (a.innerText || "").trim().slice(0, 80) }); }
    });
    return out.slice(0, 30);
  }
  const start = () => window.__petSync && window.__petSync("claude", collect, listConversations);
  if (window.__petSync) start(); else setTimeout(start, 500);
})();
