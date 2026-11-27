const find = (selector) => document.querySelector(selector);

let activeChatId = null;

function element(tag, text, parent) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (parent) parent.append(node);
  return node;
}

function inline(parent, text) {
  for (const piece of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (piece.startsWith("**") && piece.endsWith("**")) {
      element("strong", piece.slice(2, -2), parent);
    } else if (piece.startsWith("`") && piece.endsWith("`")) {
      element("code", piece.slice(1, -1), parent);
    } else {
      parent.append(document.createTextNode(piece));
    }
  }
}

function markdown(parent, text) {
  const lines = text.split("\n");
  const cells = (line) =>
    line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
  const bullet = /^\s*[-*] /;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];

    if (line.startsWith("```")) {
      const code = [];
      while (++i < lines.length && !lines[i].startsWith("```")) {
        code.push(lines[i]);
      }
      element("code", code.join("\n"), element("pre", undefined, parent));
    } else if (line.includes("|") && /^\s*\|?\s*:?-{3}/.test(lines[i + 1] || "")) {
      const table = element("table", undefined, parent);
      const head = element("thead", undefined, table);
      const header = element("tr", undefined, head);
      cells(line).forEach((cell) => inline(element("th", undefined, header), cell));

      const body = element("tbody", undefined, table);
      i += 2;
      while (i < lines.length && lines[i].includes("|")) {
        const row = element("tr", undefined, body);
        cells(lines[i++]).forEach((cell) => inline(element("td", undefined, row), cell));
      }
      i--;
    } else if (bullet.test(line)) {
      const list = element("ul", undefined, parent);
      while (i < lines.length && bullet.test(lines[i])) {
        inline(element("li", undefined, list), lines[i++].replace(bullet, ""));
      }
      i--;
    } else if (line.trim()) {
      const heading = /^#{1,6} (.*)$/.exec(line);
      inline(
        element(heading ? "h3" : "p", undefined, parent),
        heading ? heading[1] : line
      );
    }
  }
}

function renderChart(card, chart) {
  const image = element("img", undefined, card);
  image.src = chart.svg
    ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(chart.svg)}`
    : `data:image/png;base64,${chart.png_base64}`;
  image.alt = chart.title;
  image.style.maxWidth = "100%";
  image.style.height = "auto";

  const details = element("details", undefined, card);
  element("summary", "Chart data", details);

  const table = element("table", undefined, details);
  const head = element("thead", undefined, table);
  const header = element("tr", undefined, head);
  element("th", chart.x_label, header).scope = "col";
  element("th", chart.y_label, header).scope = "col";

  const body = element("tbody", undefined, table);
  chart.labels.forEach((label, index) => {
    const row = element("tr", undefined, body);
    element("td", label, row);
    element("td", String(chart.values[index]), row);
  });
}

function renderMessages(messages) {
  const root = find("#messages");
  root.replaceChildren();

  if (!messages.length) {
    const welcome = element("div", undefined, root);
    welcome.className = "chat-welcome";
    element("h2", "Welcome User", welcome);
    element("p", "Ask about your files or turn on web search.", welcome);
  }

  for (const message of messages) {
    const card = element("article", undefined, root);
    card.className = message.role;

    const name = message.role === "user" ? "You" : "VoltKart Assistant";
    const timestamp = new Date(message.timestamp).toLocaleString();
    element("div", `${name} · ${timestamp}`, card).className = "meta";

    if (message.role === "user" && typeof message.web_search === "boolean") {
      element(
        "div",
        message.web_search ? "Web search on" : "Web search off",
        card
      ).className = "meta";
    }

    if (message.chart?.svg || message.chart?.png_base64) {
      renderChart(card, message.chart);
    }

    if (!message.blocks?.length) {
      element("p", message.text, card);
      continue;
    }

    for (const block of message.blocks) {
      markdown(card, block.text);

      for (const id of block.sources) {
        const source = message.sources?.[id];
        if (!source) continue;

        const details = element("details", undefined, card);
        element("summary", `[${id}] ${source.label}`, details);

        if (source.url && /^https?:\/\//i.test(source.url)) {
          const link = element("a", source.label, details);
          link.href = source.url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
        } else if (source.query) {
          element("pre", source.query, details);
        } else {
          element(
            "p",
            source.excerpt || "See the cited page or section in the uploaded file.",
            details
          );
        }
      }
    }
  }

  root.scrollTop = root.scrollHeight;
}

function renderFiles(files) {
  const list = find("#source-list");
  const status = find("#upload-status");
  list.replaceChildren();

  for (const file of files) {
    const row = element("li", undefined, list);
    row.className = "source-row";
    element("span", file.filename, row);

    const button = element("button", "Remove", row);
    button.type = "button";
    button.className = "remove-source";
    button.setAttribute("aria-label", `Remove ${file.filename}`);

    button.addEventListener("click", async () => {
      if (!window.confirm(`Remove "${file.filename}" from VoltKart?`)) return;
      button.disabled = true;
      status.textContent = "Removing file…";

      try {
        const result = await request(
          `/api/sources/${encodeURIComponent(file.id)}`,
          { method: "DELETE" }
        );
        renderFiles(result.files);
        (list.querySelector(".remove-source") || find("#files")).focus();
        status.textContent = `Removed ${file.filename}.`;
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
  }
}

function renderChats(chats) {
  const list = find("#chat-list");
  list.replaceChildren();

  for (const chat of chats) {
    const row = element("li", undefined, list);
    const button = element("button", chat.title, row);
    button.type = "button";
    button.className = "chat-choice";
    button.setAttribute("aria-pressed", String(chat.id === activeChatId));

    button.addEventListener("click", () => {
      if (chat.id !== activeChatId) openChat(() => chat.id);
    });
  }
}

async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();

  if (!response.ok) {
    throw new Error(
      typeof data.detail === "string" ? data.detail : "Request failed."
    );
  }

  return data;
}

async function openChat(getChatId) {
  const send = find('#ask button[type="submit"]');
  const newChat = find("#new-chat");
  const deleteChat = find("#delete-chat");
  const status = find("#chat-status");

  if (send.disabled) return;
  send.disabled = true;
  newChat.disabled = true;
  deleteChat.disabled = true;
  status.textContent = "Loading chat…";

  try {
    const requestedId = await getChatId();
    const url = requestedId == null
      ? "/api/state"
      : `/api/state?chat_id=${encodeURIComponent(requestedId)}`;
    const state = await request(url);

    if (state.chat_id !== activeChatId) find("#ask").reset();
    activeChatId = state.chat_id;
    find("#export-chat").href = `/api/export?chat_id=${encodeURIComponent(activeChatId)}`;

    renderChats(state.chats);
    renderFiles(state.files);
    renderMessages(state.messages);
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    send.disabled = false;
    newChat.disabled = false;
    deleteChat.disabled = activeChatId === null;
  }
}

function formHandler(selector, statusSelector, pending, run) {
  const form = find(selector);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();

    const button = form.querySelector('button[type="submit"]');
    const status = find(statusSelector);
    if (button.disabled) return;

    button.disabled = true;
    status.textContent = pending;
    try {
      status.textContent = await run(form);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

formHandler("#upload", "#upload-status", "Importing files…", async (form) => {
  const body = new FormData();
  for (const file of find("#files").files) body.append("files", file);

  const result = await request("/api/upload", { method: "POST", body });
  renderFiles(result.files);
  form.reset();

  return [
    `${result.added.length} file(s) processed.`,
    ...result.errors.map((item) => `${item.file} — ${item.error}`)
  ].join("\n");
});

formHandler("#ask", "#chat-status", "Looking up evidence…", async () => {
  const chatId = activeChatId;
  if (chatId === null) return "Open or create a chat first.";

  const question = find("#question");
  const searchToggle = find("#web-search");
  const text = question.value.trim();
  const webSearch = searchToggle.checked;

  if (!text) return "Enter a question.";

  const result = await request("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, web_search: webSearch, chat_id: chatId })
  });

  if (activeChatId !== chatId) return "";

  renderMessages(result.messages);
  if (question.value.trim() === text) question.value = "";
  if (searchToggle.checked === webSearch) searchToggle.checked = false;

  return "";
});

find("#new-chat").addEventListener("click", () => {
  openChat(async () => {
    const chat = await request("/api/chats", { method: "POST" });
    return chat.id;
  });
});

find("#delete-chat").addEventListener("click", () => {
  const chatId = activeChatId;
  if (chatId === null || find('#ask button[type="submit"]').disabled) return;
  if (!window.confirm("Permanently delete this chat and all its messages?")) return;

  openChat(async () => {
    const result = await request(`/api/chats/${encodeURIComponent(chatId)}`, {
      method: "DELETE"
    });
    return result.next_chat_id;
  });
});

openChat(() => null);