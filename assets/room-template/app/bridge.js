"use strict";
// Optional bearer for this page only. Never save it in URLs, cookies or local storage.
const roomRequest = (() => {
  let token = "", locked = false;
  function unlock() {
    if (locked) return;
    locked = true;
    const box = document.createElement("dialog");
    box.setAttribute("aria-label", "本机群聊授权");
    box.innerHTML = '<div class="pane col"><h2>本机群聊授权</h2>' +
      '<p>输入启动本群时设置的 FOURCHAT_BRIDGE_TOKEN。仅在当前页面使用。</p>' +
      '<label>群令牌 <input class="textfield" type="password" autocomplete="off"></label>' +
      '<button type="button" class="primary">读取本群</button></div>';
    document.body.append(box);
    const input = box.querySelector("input");
    const button = box.querySelector("button");
    button.addEventListener("click", () => {
      if (!input.value) return;
      token = input.value;
      input.value = "";
      box.close("unlock");
    });
    input.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.isComposing) button.click();
    });
    box.addEventListener("close", () => {
      box.remove();
      if (box.returnValue === "unlock") {
        locked = false;
        window.dispatchEvent(new Event("room-unlocked"));
      } else {
        // Escape cancels the prompt. Reload the page to try again.
        token = "";
      }
    });
    box.showModal();
    input.focus();
  }
  return async function(path, options = {}) {
    if (locked) throw new Error("未授权，请输入群令牌或重新打开页面。");
    const headers = new Headers(options.headers);
    if (token) headers.set("Authorization", "Bearer " + token);
    const res = await fetch(path, {...options, headers, mode:"same-origin", redirect:"error"});
    if (res.status === 401) unlock();
    return res;
  };
})();
