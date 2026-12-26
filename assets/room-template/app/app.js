const chat = document.querySelector("#chat");
const shell = document.querySelector(".shell");
const composer = document.querySelector("#composer");
const input = document.querySelector("#messageInput");
const audience = document.querySelector("#audience");
const sendButton = document.querySelector("#sendButton");
const refreshButton = document.querySelector("#refreshButton");
const themeButton = document.querySelector("#themeButton");
const themeColor = document.querySelector("#themeColor");
const phase = document.querySelector("#phase");
const roomTitle = document.querySelector("#roomTitle");
const brandLabel = document.querySelector("#brandLabel");
const participantCount = document.querySelector("#participantCount");
const userName = document.querySelector("#userName");
const codexState = document.querySelector("#codexState");
const hermesState = document.querySelector("#hermesState");
const claudeState = document.querySelector("#claudeState");
const workflowStatus = document.querySelector("#workflowStatus");
const decisionCount = document.querySelector("#decisionCount");
const agentStatus = document.querySelector("#agentStatus");
const panel = document.querySelector("#panel");
const panelBackdrop = document.querySelector("#panelBackdrop");
const panelTitle = document.querySelector("#panelTitle");
const panelBody = document.querySelector("#panelBody");
const closePanel = document.querySelector("#closePanel");
const syncStatus = document.querySelector("#syncStatus");

const speakerClasses = new Set(["user", "hermes", "antigravity", "codex", "claude-code", "system"]);
const avatarLabels = {
  user: "主",
  codex: "Co",
  hermes: "He",
  antigravity: "Ag",
  "claude-code": "Cl",
  system: "系",
};

let snapshot = {
  messages: [],
  state_md: "",
  decision_queue_md: "",
  hermes_enabled: false,
  claude_code_auth: { state: "unknown", auth_method: "none" },
  session: {},
};
let lastMessageSignature = "";
let renderedMessageIds = new Set();
let isLoading = false;
let panelTrigger = null;
const MESSAGE_WINDOW_INITIAL = 60;
const MESSAGE_WINDOW_STEP = 120;
const FOLD_CHAR_THRESHOLD = 600;
let messageWindow = MESSAGE_WINDOW_INITIAL;
const expandedMessages = new Set();
const systemThemeQuery = window.matchMedia("(prefers-color-scheme: dark)");

function themeStorageKey() {
  const projectId = snapshot.session?.project_id || snapshot.session?.project || "local";
  return `fourchat:${projectId}:theme`;
}

function preferredTheme() {
  try {
    const stored = localStorage.getItem(themeStorageKey());
    if (stored === "light" || stored === "dark") return stored;
  } catch (_) {
    // Storage can be disabled in hardened local browsers.
  }
  return systemThemeQuery.matches ? "dark" : "light";
}

function setTheme(theme, persist = false) {
  document.documentElement.dataset.theme = theme;
  themeColor.setAttribute("content", theme === "dark" ? "#090d18" : "#edf0f6");
  themeButton.setAttribute("aria-label", theme === "dark" ? "切换到浅色主题" : "切换到深色主题");
  themeButton.setAttribute("title", theme === "dark" ? "浅色主题" : "深色主题");
  if (persist) {
    try {
      localStorage.setItem(themeStorageKey(), theme);
    } catch (_) {
      // Theme still applies for the current page when storage is unavailable.
    }
  }
}

function timeLabel(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function dayKey(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "unknown";
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

function dayLabel(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "较早消息";
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "今天";
  if (date.toDateString() === yesterday.toDateString()) return "昨天";
  return date.toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
}

function displayName(identity) {
  const defaults = {
    user: "用户",
    hermes: "Hermes",
    codex: "Codex",
    "claude-code": "Claude Code",
    system: "系统",
    all: "四方",
  };
  const names = { ...defaults, ...(snapshot.session?.display_names || {}) };
  return names[identity] || identity;
}

function appendInlineText(parent, text) {
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) parent.append(document.createTextNode(text.slice(cursor, match.index)));
    const token = match[0];
    const element = document.createElement(token.startsWith("`") ? "code" : "strong");
    element.textContent = token.startsWith("`") ? token.slice(1, -1) : token.slice(2, -2);
    parent.append(element);
    cursor = match.index + token.length;
  }
  if (cursor < text.length) parent.append(document.createTextNode(text.slice(cursor)));
}

function renderRichText(container, source) {
  container.replaceChildren();
  const text = String(source || "").replace(/\r\n?/g, "\n");
  const lines = text.split("\n");
  let paragraphLines = [];
  let activeList = null;
  let codeLines = null;

  function flushParagraph() {
    if (!paragraphLines.length) return;
    const paragraph = document.createElement("p");
    paragraphLines.forEach((line, index) => {
      if (index) paragraph.append(document.createElement("br"));
      appendInlineText(paragraph, line);
    });
    container.append(paragraph);
    paragraphLines = [];
  }

  function closeList() {
    activeList = null;
  }

  function flushCode() {
    if (codeLines === null) return;
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = codeLines.join("\n");
    pre.append(code);
    container.append(pre);
    codeLines = null;
  }

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      flushParagraph();
      closeList();
      if (codeLines === null) codeLines = [];
      else flushCode();
      continue;
    }
    if (codeLines !== null) {
      codeLines.push(line);
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      closeList();
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      closeList();
      const element = document.createElement(heading[1].length <= 2 ? "h3" : "h4");
      appendInlineText(element, heading[2]);
      container.append(element);
      continue;
    }

    const unordered = line.match(/^\s*[-*]\s+(.+)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (unordered || ordered) {
      flushParagraph();
      const tag = ordered ? "ol" : "ul";
      if (!activeList || activeList.tagName.toLowerCase() !== tag) {
        activeList = document.createElement(tag);
        container.append(activeList);
      }
      const item = document.createElement("li");
      appendInlineText(item, (ordered || unordered)[1]);
      activeList.append(item);
      continue;
    }

    const quote = line.match(/^>\s?(.+)$/);
    if (quote) {
      flushParagraph();
      closeList();
      const blockquote = document.createElement("blockquote");
      appendInlineText(blockquote, quote[1]);
      container.append(blockquote);
      continue;
    }

    closeList();
    paragraphLines.push(line);
  }

  flushParagraph();
  flushCode();
}

function messagesSignature(items) {
  return items.map(messageKey).join("|");
}

function jumpScroll(top) {
  chat.style.scrollBehavior = "auto";
  chat.scrollTop = top;
  chat.style.scrollBehavior = "";
}

function messageKey(item) {
  return item.id || `${item.timestamp}:${item.speaker}:${item.text}`;
}

function renderMessages() {
  const items = Array.isArray(snapshot.messages) ? snapshot.messages : [];
  const signature = `w${messageWindow}|${messagesSignature(items)}`;
  if (signature === lastMessageSignature) return;

  const nearBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 140;
  const previousScrollTop = chat.scrollTop;
  lastMessageSignature = signature;
  chat.replaceChildren();

  if (!items.length) {
    renderedMessageIds = new Set();
    const empty = document.createElement("div");
    empty.className = "chat-empty";
    const title = document.createElement("strong");
    title.textContent = "房间已就绪";
    const body = document.createElement("span");
    body.textContent = "在下方输入任务，或把问题交给四方共同讨论。";
    empty.append(title, body);
    chat.append(empty);
    return;
  }

  const hiddenCount = Math.max(0, items.length - messageWindow);
  const visibleItems = hiddenCount > 0 ? items.slice(-messageWindow) : items;
  if (hiddenCount > 0) {
    const earlier = document.createElement("button");
    earlier.type = "button";
    earlier.className = "load-earlier";
    earlier.textContent = `显示更早的 ${hiddenCount} 条消息`;
    earlier.addEventListener("click", () => {
      const oldHeight = chat.scrollHeight;
      const oldTop = chat.scrollTop;
      for (const item of items) renderedMessageIds.add(messageKey(item));
      messageWindow += MESSAGE_WINDOW_STEP;
      renderMessages();
      jumpScroll(chat.scrollHeight - oldHeight + oldTop);
    });
    chat.append(earlier);
  }

  let previousDay = "";
  const hadRenderedMessages = renderedMessageIds.size > 0;
  const nextMessageIds = new Set();
  for (const item of visibleItems) {
    const itemKey = messageKey(item);
    nextMessageIds.add(itemKey);
    const currentDay = dayKey(item.timestamp);
    if (currentDay !== previousDay) {
      const separator = document.createElement("div");
      separator.className = "date-separator";
      separator.textContent = dayLabel(item.timestamp);
      chat.append(separator);
      previousDay = currentDay;
    }

    const rawSpeaker = item.speaker || "system";
    const speaker = speakerClasses.has(rawSpeaker) ? rawSpeaker : "system";
    const target = item.audience || "all";
    const article = document.createElement("article");
    article.className = `message ${speaker}`;
    if (hadRenderedMessages && !renderedMessageIds.has(itemKey)) article.classList.add("is-new");
    if (item.kind) article.dataset.kind = item.kind;

    const avatar = document.createElement("div");
    avatar.className = "message-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = avatarLabels[speaker] || "·";

    const body = document.createElement("div");
    body.className = "message-body";

    const meta = document.createElement("div");
    meta.className = "meta";
    const badge = document.createElement("span");
    badge.className = "speaker-badge";
    badge.textContent = displayName(rawSpeaker);
    const targetLabel = document.createElement("span");
    targetLabel.className = "audience-label";
    targetLabel.textContent = displayName(target);
    const time = document.createElement("time");
    time.dateTime = item.timestamp || "";
    time.textContent = timeLabel(item.timestamp);
    meta.append(badge, targetLabel, time);

    const bubble = document.createElement("div");
    bubble.className = "bubble rich-text";
    renderRichText(bubble, item.text || "");

    body.append(meta, bubble);

    const foldable = speaker !== "system" && (item.text || "").length > FOLD_CHAR_THRESHOLD;
    if (foldable) {
      bubble.classList.add("is-foldable");
      const folded = !expandedMessages.has(itemKey);
      bubble.classList.toggle("is-folded", folded);
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "fold-toggle";
      toggle.textContent = folded ? "展开全文" : "收起";
      toggle.setAttribute("aria-expanded", String(!folded));
      toggle.addEventListener("click", () => {
        const nowFolded = bubble.classList.toggle("is-folded");
        if (nowFolded) expandedMessages.delete(itemKey);
        else expandedMessages.add(itemKey);
        toggle.textContent = nowFolded ? "展开全文" : "收起";
        toggle.setAttribute("aria-expanded", String(!nowFolded));
        if (nowFolded) article.scrollIntoView({ block: "nearest" });
      });
      body.append(toggle);
    }

    article.append(avatar, body);
    chat.append(article);
  }
  renderedMessageIds = nextMessageIds;

  if (nearBottom || previousScrollTop === 0) jumpScroll(chat.scrollHeight);
  else jumpScroll(previousScrollTop);
}

function countDecisionItems(md) {
  const taskMatches = String(md || "").match(/^\s*[-*]\s+\[ \]\s+/gm);
  return taskMatches ? taskMatches.length : 0;
}

function stateSummary(md) {
  const heading = String(md || "").match(/^#{1,3}\s+(.+)$/m);
  if (!heading) return md ? "共享状态已同步" : "等待共享状态";
  return heading[1].replace(/\*\*/g, "").slice(0, 32);
}

function phaseLabel(value) {
  const raw = String(value || "");
  if (!raw) return "本地协作控制面";
  return raw.replace(/[-_]+/g, " ");
}

function renderHeader() {
  const participants = snapshot.session?.participants;
  roomTitle.textContent = snapshot.session?.room_name || "四方协作空间";
  brandLabel.textContent = snapshot.session?.brand_label || "SIFANG / PROJECT ROOM";
  participantCount.textContent = `${Array.isArray(participants) ? participants.length : 4} 席协作`;
  phase.textContent = phaseLabel(snapshot.session?.phase || snapshot.session?.project_name || snapshot.session?.project);
  userName.textContent = displayName("user");
  workflowStatus.textContent = stateSummary(snapshot.state_md);
  const count = countDecisionItems(snapshot.decision_queue_md);
  decisionCount.textContent = count ? `${count} 项待决` : "队列已清";
  document.querySelector('.status-card[data-panel="decisions"]')?.classList.toggle("is-actionable", count > 0);
  const codexPending = Number(snapshot.delivery_states?.codex?.pending || 0);
  codexState.textContent = codexPending ? `${codexPending} 条待检索` : "按任务检索";
  for (const name of ["hermes","antigravity"]) {
    const hidden = !participants?.includes(name);
    document.querySelector(".agent-chip." + name).hidden = hidden;
    document.querySelector("option[value=" + name + "]").hidden = hidden;
  }
  document.querySelector("#antigravityState").textContent = "按任务读取";
  hermesState.textContent = snapshot.hermes_enabled ? "可唤醒" : "队列模式";
  const claudeReady = snapshot.claude_code_auth?.state === "authenticated";
  const claudeUnavailable = snapshot.claude_code_auth?.state === "unavailable";
  claudeState.textContent = claudeReady ? "已认证" : (claudeUnavailable ? "状态未知" : "未核验");
  const claudeChip = document.querySelector(".agent-chip.claude-code");
  claudeChip.classList.toggle("ready", claudeReady);
  claudeChip.querySelector(".agent-indicator").setAttribute(
    "aria-label",
    claudeReady ? "Claude Code 已认证" : "Claude Code 未核验",
  );
  if (snapshot.hermes_enabled && claudeReady) agentStatus.textContent = `Codex ${codexPending ? "待检索" : "按任务"} · Hermes 可唤醒 · Claude 队列`;
  else if (snapshot.hermes_enabled) agentStatus.textContent = "Codex 按任务 · Hermes 可唤醒 · Claude 队列";
  else agentStatus.textContent = claudeReady ? "Codex 按任务 · Claude 队列" : "三席队列模式";
  document.title = snapshot.session?.room_name || "四方协作空间";
}

async function loadSnapshot(force = false) {
  if (isLoading && !force) return;
  isLoading = true;
  refreshButton.classList.add("is-spinning");
  syncStatus.textContent = "正在同步四方群聊";
  try {
    const response = await roomRequest("/api/snapshot", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    snapshot = payload && typeof payload === "object" ? payload : snapshot;
    setTheme(preferredTheme());
    document.body.classList.remove("offline");
    renderHeader();
    renderMessages();
    syncStatus.textContent = "四方群聊已同步";
  } catch (error) {
    document.body.classList.add("offline");
    phase.textContent = "连接暂不可用";
    agentStatus.textContent = "等待本地服务恢复";
    syncStatus.textContent = `同步失败：${error.message}`;
  } finally {
    isLoading = false;
    window.setTimeout(() => refreshButton.classList.remove("is-spinning"), 420);
  }
}

async function sendMessage(event) {
  event.preventDefault();
  const text = input.value.trim();
  if (!text || sendButton.disabled) return;
  const target = audience.value;
  const endpoint = target === "hermes" && snapshot.hermes_enabled ? "/api/hermes" : "/api/classic/send";
  const body = endpoint === "/api/hermes"
    ? { text }
    : { speaker: "user", audience: target, kind: "message", text };

  sendButton.disabled = true;
  input.value = "";
  input.style.height = "52px";
  syncStatus.textContent = `正在发送给${displayName(target)}`;
  try {
    const response = await roomRequest(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Room-Token": snapshot.token },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error || `HTTP ${response.status}`);
    }
    await loadSnapshot(true);
    syncStatus.textContent = "发送成功";
  } catch (error) {
    input.value = text;
    input.dispatchEvent(new Event("input"));
    phase.textContent = "发送失败 · 内容已保留";
    syncStatus.textContent = `发送失败：${error.message}`;
  } finally {
    sendButton.disabled = false;
    input.focus();
  }
}

function addAgentDetail(name, role, status) {
  const item = document.createElement("div");
  item.className = "agent-detail";
  const title = document.createElement("strong");
  title.textContent = name;
  const detail = document.createElement("span");
  detail.textContent = `${role} · ${status}`;
  item.append(title, detail);
  panelBody.append(item);
}

function openPanel(kind, trigger) {
  panelTrigger = trigger || document.activeElement;
  panelBody.className = "panel-body";
  panelBody.replaceChildren();
  if (kind === "decisions") {
    panelTitle.textContent = "决策队列";
    panelBody.classList.add("rich-text");
    renderRichText(panelBody, snapshot.decision_queue_md || "当前没有待决事项。\n\n新的授权与晋升决定会显示在这里。");
  } else if (kind === "agents") {
    panelTitle.textContent = "四方席位";
    addAgentDetail(displayName("user"), "决策与输入", "当前网页席位");
    const codexPending = Number(snapshot.delivery_states?.codex?.pending || 0);
    addAgentDetail("Codex", "构建与执行", codexPending ? `${codexPending} 条消息待当前任务检索` : "按任务主动检索，不是后台常驻");
    if (snapshot.session?.participants?.includes("antigravity")) addAgentDetail("Antigravity", "主窗口留言", "按任务读取");
    if (snapshot.session?.participants?.includes("hermes")) addAgentDetail("Hermes", "复核与历史连续性", snapshot.hermes_enabled ? "本地适配器可唤醒" : "当前为队列模式");
    const claudeReady = snapshot.claude_code_auth?.state === "authenticated";
    addAgentDetail("Claude Code", "独立核验", claudeReady ? "本机 CLI 已认证" : "本机 CLI 未核验，消息进入队列");
  } else {
    panelTitle.textContent = "共享状态";
    panelBody.classList.add("rich-text");
    renderRichText(panelBody, snapshot.state_md || "共享状态尚未写入。四方仍可通过消息流直接协作。");
  }
  panelBackdrop.hidden = false;
  shell.inert = true;
  requestAnimationFrame(() => panel.classList.add("open"));
  panel.setAttribute("aria-hidden", "false");
  document.body.classList.add("panel-open");
  closePanel.focus();
}

function closeSidePanel() {
  panel.classList.remove("open");
  panel.setAttribute("aria-hidden", "true");
  document.body.classList.remove("panel-open");
  shell.inert = false;
  window.setTimeout(() => {
    if (!panel.classList.contains("open")) panelBackdrop.hidden = true;
  }, 230);
  panelTrigger?.focus?.();
}

setTheme(preferredTheme());

themeButton.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(next, true);
});

systemThemeQuery.addEventListener("change", (event) => {
  try {
    if (!localStorage.getItem(themeStorageKey())) setTheme(event.matches ? "dark" : "light");
  } catch (_) {
    setTheme(event.matches ? "dark" : "light");
  }
});

input.addEventListener("input", () => {
  input.style.height = "52px";
  input.style.height = `${Math.min(input.scrollHeight, 150)}px`;
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !event.shiftKey) {
    event.preventDefault();
    composer.requestSubmit();
  }
});

composer.addEventListener("submit", sendMessage);
refreshButton.addEventListener("click", () => loadSnapshot(true));
closePanel.addEventListener("click", closeSidePanel);
panelBackdrop.addEventListener("click", closeSidePanel);
panel.addEventListener("keydown", (event) => {
  if (event.key !== "Tab" || !panel.classList.contains("open")) return;
  const focusable = [...panel.querySelectorAll("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])")]
    .filter((element) => !element.disabled && element.getAttribute("aria-hidden") !== "true");
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (focusable.length === 1 || (!event.shiftKey && document.activeElement === last)) {
    event.preventDefault();
    first.focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && panel.classList.contains("open")) closeSidePanel();
});
document.querySelectorAll("[data-panel]").forEach((button) => {
  button.addEventListener("click", () => openPanel(button.dataset.panel, button));
});

window.addEventListener("room-unlocked", () => loadSnapshot(true));
loadSnapshot();
window.setInterval(loadSnapshot, 5000);
