"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  files: [],
  ref: "",
  doc: null,
  view: "read",
  baseline: "",
  diff: null,
  history: null,
  comparison: 0,
  showUnchanged: false,
  change: -1,
  selection: null,
  editing: null,
  loading: 0,
};
const integer = new Intl.NumberFormat("zh-CN");
const narrowEditor = window.matchMedia("(max-width: 700px)");

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, click, className = "button quiet") {
  const node = element("button", className, label);
  node.type = "button";
  node.addEventListener("click", click);
  return node;
}

function shortened(text, limit) {
  const chars = Array.from(text.replace(/\s+/gu, " ").trim());
  return chars.length > limit ? chars.slice(0, limit).join("") + "…" : chars.join("");
}

async function request(path, parameters = {}, data) {
  const query = new URLSearchParams(parameters).toString();
  const options = data === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  };
  const response = await fetch(path + (query ? "?" + query : ""), options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "操作失败。");
  return value;
}

let messageTimer;
function message(text, error = false) {
  const banner = $("message");
  banner.textContent = text;
  banner.classList.toggle("error", error);
  banner.hidden = !text;
  clearTimeout(messageTimer);
  if (text && !error) messageTimer = setTimeout(() => { banner.hidden = true; }, 4500);
}

function handle(error) {
  message(error.message, true);
}

function renderFiles() {
  $("file-count").textContent = state.files.length || "";
  $("files").replaceChildren(...state.files.map((file) => {
    const entry = button(file.name, () => loadDocument(file.ref).catch(handle), "file-button");
    entry.title = file.name;
    if (file.ref === state.ref) entry.setAttribute("aria-current", "true");
    return entry;
  }));
}

async function refreshFiles(requestedFile) {
  const data = await request("/api/files");
  $("project-name").textContent = data.project;
  state.files = data.files.sort((a, b) => b.stamp.localeCompare(a.stamp) || b.name.localeCompare(a.name));
  $("empty").hidden = state.files.length > 0;
  if (!state.files.length) {
    state.loading += 1;
    state.ref = "";
    state.doc = null;
    state.diff = null;
    state.history = null;
    state.comparison += 1;
    clearSelection();
    $("document").hidden = true;
    $("notes-rail").hidden = !state.editing;
    $("notes").replaceChildren();
    $("note-scope").hidden = true;
    $("history-source").hidden = true;
    $("closed-list").replaceChildren();
    $("closed-notes").hidden = true;
    $("notes-count").textContent = "";
    placeEditor();
    renderFiles();
    return;
  }
  const selected = requestedFile
    ? state.files.find((file) => file.name === requestedFile)
    : state.files.find((file) => file.ref === state.ref) || state.files[0];
  if (!selected) {
    renderFiles();
    message("指定的稿件已不在缓冲区，请从稿件列表选择。", true);
    return;
  }
  await loadDocument(selected.ref);
}

async function fetchDocument(ref, replyTarget = "") {
  const doc = await request("/api/document", { ref, reply_target: replyTarget });
  // Older running servers returned every note for the event. Never mix versions.
  doc.notes = doc.notes.filter((note) => note.version_id === doc.id);
  return doc;
}

async function loadDocument(ref) {
  const turn = ++state.loading;
  const doc = await fetchDocument(ref);
  if (turn !== state.loading) return;
  const same = state.doc?.id === doc.id;
  state.ref = ref;
  state.doc = doc;
  state.history = null;
  state.comparison += 1;
  if (!same) {
    state.baseline = doc.baseline;
    state.diff = null;
    state.change = -1;
    $("diff-blocks").replaceChildren();
    $("notes-rail").scrollTop = 0;
    $("closed-notes").open = false;
  }
  clearSelection();
  $("empty").hidden = true;
  $("document").hidden = false;
  $("notes-rail").hidden = false;
  renderFiles();
  renderDocument();
  if (same) {
    if (state.view === "diff" && !state.baseline) showView("read");
    if (state.view === "diff" && !state.diff) await loadDiff();
    return;
  }
  showView(state.baseline ? "diff" : "read");
  if (state.baseline) await loadDiff();
}

function renderDocument() {
  const doc = state.doc;
  $("document-name").textContent = doc.name;
  $("document-meta").textContent = integer.format(doc.characters) + " 字符 · " + (doc.reviewed ? "本版已审" : "待审");
  $("finish").textContent = doc.reviewed ? "重新打开审阅" : "标记本版已审";
  $("finish").classList.toggle("primary", !doc.reviewed);
  const list = $("baseline");
  list.replaceChildren(new Option("选择旧版", ""), ...doc.options.map((item) => new Option(item.label, item.ref)));
  if (state.baseline && !doc.options.some((item) => item.ref === state.baseline)) {
    state.baseline = "";
  }
  list.value = state.baseline;
  placeEditor();
  renderManuscript();
  if (state.view === "diff" && state.diff) renderDiff();
  renderNotes();
}

function currentMarks() {
  return state.doc.notes.filter((note) => note.placement && note.state !== "withdrawn");
}

// Offsets from the review store count Unicode code points, including across diff spans.
function appendMarkedText(body, text, start, marks) {
  const chars = Array.from(text);
  const end = start + chars.length;
  const hits = marks.filter(({ placement: [a, b] }) => a < end && b > start);
  if (!hits.length) {
    body.append(text);
    return end;
  }
  const boundaries = [...new Set([start, end, ...hits.flatMap((note) => note.placement)])]
    .filter((pos) => pos >= start && pos <= end)
    .sort((a, b) => a - b);
  for (let i = 1; i < boundaries.length; i += 1) {
    const from = boundaries[i - 1];
    const to = boundaries[i];
    const piece = chars.slice(from - start, to - start).join("");
    const notes = hits.filter((item) => item.placement[0] <= from && item.placement[1] >= to);
    if (notes.length) {
      const highlight = element("mark", "note-highlight", piece);
      highlight.classList.toggle("confirmed-mark", notes.every((note) => note.state === "confirmed"));
      highlight.dataset.notes = notes.map((note) => note.id).join(" ");
      highlight.title = shortened(notes.map((note) => note.body).join("\n"), 100);
      body.append(highlight);
    } else {
      body.append(piece);
    }
  }
  return end;
}

function renderManuscript() {
  const body = document.createDocumentFragment();
  appendMarkedText(body, state.doc.text, 0, currentMarks());
  $("manuscript").replaceChildren(body);
}

function showView(view) {
  state.view = view;
  if (view === "read") {
    state.comparison += 1;
    if (state.history) {
      state.history = null;
      renderNotes();
    }
  }
  $("read-mode").setAttribute("aria-pressed", String(view === "read"));
  $("diff-mode").setAttribute("aria-pressed", String(view === "diff"));
  $("reading-view").hidden = view !== "read";
  $("diff-view").hidden = view !== "diff";
  $("unchanged-control").hidden = view !== "diff";
  clearSelection();
}

async function loadDiff(withHistory = false) {
  if (!state.baseline) {
    showView("read");
    $("baseline").focus();
    message("选一份旧稿，就能查看两版之间的改动。");
    return;
  }
  const baseline = state.baseline;
  const version = state.doc.id;
  const turn = ++state.comparison;
  state.history = null;
  showView("diff");
  state.diff = null;
  state.change = -1;
  renderNotes();
  $("diff-summary").textContent = "正在对照这两版";
  $("diff-blocks").replaceChildren();
  updateNavigation();
  const [diff, history] = await Promise.all([
    request("/api/diff", { old: baseline, new: "snapshot/" + version }),
    withHistory ? fetchDocument(baseline, version) : null,
  ]);
  if (turn !== state.comparison || state.doc?.id !== version || state.baseline !== baseline) return;
  state.diff = diff;
  if (history && history.id === diff.old_id) state.history = history;
  renderDiff();
  renderNotes();
}

const CHANGE_NAMES = {
  insert: "新增",
  delete: "删除",
  replace: "改写",
  format: "空白或分段格式",
};

function renderDiff() {
  const { blocks, reused, total, old_name: oldName } = state.diff;
  const changed = blocks.filter((block) => block.kind !== "format").length;
  $("diff-summary").textContent = !blocks.length
    ? "两版正文一致"
    : `${changed} 处正文改动${blocks.length > changed ? ` · ${blocks.length - changed} 处格式改动` : ""} · ${integer.format(reused)} / ${integer.format(total)} 字符位于正文相同的段落`;
  $("diff-summary").title = "对照版本：" + oldName;
  $("diff-blocks").replaceChildren(...diffEntries(blocks));
  updateNavigation();
}

function diffEntries(blocks) {
  const entries = [];
  const text = Array.from(state.doc.text);
  const marks = state.history ? [] : currentMarks();
  const originals = state.history?.notes.filter((note) => note.state !== "withdrawn") || [];
  let position = 0;
  let oldPosition = 0;
  function appendUnchanged(end) {
    if (!state.showUnchanged) return;
    const excerpt = text.slice(position, end).join("");
    if (!excerpt.trim()) return;
    const section = element("section", "paper same-block");
    const body = element("div", "diff-text");
    body.dataset.textOffset = String(position);
    // The gap between change blocks is identical in both versions. Even a
    // repeated quote can be located here by its exact old snapshot offset.
    const shared = originals
      .filter((note) => note.start_pos < oldPosition + end - position && note.end_pos > oldPosition)
      .map((note) => ({ ...note, placement: note.placement.map((p) => p - oldPosition + position) }));
    appendMarkedText(body, excerpt, position, marks.concat(shared));
    section.append(element("h3", "", "相同部分"), body);
    entries.push(section);
  }
  for (const [index, block] of blocks.entries()) {
    appendUnchanged(block.new_range[0]);
    entries.push(renderBlock(block, index, text, marks, originals));
    position = block.new_range[1];
    oldPosition = block.old_range[1];
  }
  appendUnchanged(text.length);
  return entries;
}

function diffColumn(label, pieces, offset, marks, editable) {
  const column = element("section", "diff-column");
  const body = element("div", "diff-text");
  if (editable) body.dataset.textOffset = String(offset);
  for (const [kind, text] of pieces) {
    if (!text) continue;
    const part = kind === "equal" ? body : element("span", "diff-" + kind);
    offset = appendMarkedText(part, text, offset, marks);
    if (part !== body) body.append(part);
  }
  column.append(element("h4", "", label), body);
  return column;
}

function contextLine(excerpt, text, offset, after, marks) {
  const line = element("p", after ? "context end" : "context");
  // The server trims the nearest nonempty line on each side of the block.
  const length = Array.from(excerpt).length;
  if (after) {
    while (offset < text.length && /\s/u.test(text[offset])) offset++;
  } else {
    while (offset > 0 && /\s/u.test(text[offset - 1])) offset--;
    offset -= length;
  }
  if (offset >= 0 && text.slice(offset, offset + length).join("") === excerpt) {
    line.dataset.textOffset = String(offset);
    appendMarkedText(line, excerpt, offset, marks);
  } else {
    line.append(excerpt);
  }
  return line;
}

function renderBlock(block, index, text, marks, originals) {
  const card = element("article", "paper change-block");
  card.id = "change-" + index;
  card.classList.toggle("current-change", index === state.change);
  const header = element("header", "change-header");
  const title = CHANGE_NAMES[block.kind] + (block.moved ? ` · 含 ${block.moved} 段移位` : "");
  header.append(
    element("h3", "", title),
    element("span", "line-place", `旧版第 ${block.old_line} 行 · 新版第 ${block.new_line} 行`),
  );
  card.append(header);
  if (!state.showUnchanged && block.previous) {
    card.append(contextLine(block.previous, text, block.new_range[0], false, marks));
  }
  const columns = element("div", "diff-columns");
  columns.append(
    diffColumn("旧版", block.before, block.old_range[0], originals, false),
    diffColumn("新版", block.after, block.new_range[0], marks, true),
  );
  card.append(columns);
  if (!state.showUnchanged && block.next) {
    card.append(contextLine(block.next, text, block.new_range[1], true, marks));
  }
  return card;
}

function updateNavigation() {
  const total = state.diff?.blocks.length || 0;
  $("previous-change").disabled = state.change <= 0;
  $("next-change").disabled = state.change >= total - 1;
}

function selectChange(index) {
  $("change-" + state.change)?.classList.remove("current-change");
  state.change = index;
  $("change-" + index)?.classList.add("current-change");
  updateNavigation();
}

function goChange(index) {
  if (index < 0 || index >= (state.diff?.blocks.length || 0)) return;
  selectChange(index);
  $("change-" + index).scrollIntoView({ block: "start", behavior: "smooth" });
}

function renderNotes() {
  const scope = $("note-scope");
  const versions = state.doc.options.filter((item) => item.ref.startsWith("snapshot/") && item.has_notes !== false);
  scope.hidden = !versions.length;
  scope.replaceChildren(
    new Option(state.history ? "返回本稿批注" : "查看历史批注…", ""),
    ...versions.map((item) => new Option(item.label, item.ref)),
  );
  scope.value = state.history ? "snapshot/" + state.history.id : "";
  $("history-source").hidden = !state.history;
  $("history-source").textContent = state.history ? "当前查看旧稿 · " + state.history.name : "";
  $("notes-title").textContent = state.history ? "历史批注" : "本稿批注";
  const { notes } = state.history || state.doc;
  const active = notes.filter((note) => note.state === "open");
  const others = notes.filter((note) => note.state !== "open");
  $("notes-count").textContent = active.length;
  $("notes-empty").hidden = notes.length > 0 || Boolean(state.editing);
  $("notes").replaceChildren(...active.map(renderNote));
  $("closed-notes").hidden = !others.length;
  $("closed-count").textContent = `已确认或撤回 · ${others.length}`;
  $("closed-list").replaceChildren(...others.map(renderNote));
}

function renderNote(note) {
  const card = element("article", "note-card");
  card.id = "note-" + note.id;
  const quote = shortened(note.quote, 42);
  const label = note.state === "withdrawn"
    ? element("p", "note-anchor", quote)
    : button(quote, () => goNote(note), "note-anchor");
  label.title = note.quote;
  card.append(label, element("p", "note-text", note.body));
  if (note.reply) {
    const response = element("div", "agent-reply");
    response.append(
      element("span", "", "改稿说明" + (note.reply_version !== state.doc.id ? " · " + note.reply_name : "")),
      element("p", "note-text", note.reply),
    );
    card.append(response);
  }
  const actions = element("div", "note-actions");
  if (note.state === "open") {
    actions.append(
      button("编辑", () => openEditor(note)),
      button("撤回", () => setNoteState(note, "withdrawn").catch(handle)),
      button("确认", () => setNoteState(note, "confirmed").catch(handle), "button quiet accept"),
    );
  } else {
    actions.append(
      element("span", "", note.state === "confirmed" ? "你已确认" : "已撤回"),
      button("恢复待复核", () => setNoteState(note, "open").catch(handle)),
    );
  }
  card.append(actions);
  return card;
}

function noteMarks(id) {
  const root = state.view === "diff" ? $("diff-blocks") : $("manuscript");
  return [...root.querySelectorAll(`mark[data-notes~="${id}"]`)];
}

let focusTimer;
function emphasizeNote(id, marks) {
  const clear = () => {
    document.querySelectorAll(".focused-mark").forEach((node) => node.classList.remove("focused-mark"));
    document.querySelector(".focused-note")?.classList.remove("focused-note");
  };
  clearTimeout(focusTimer);
  clear();
  marks.forEach((mark) => mark.classList.add("focused-mark"));
  $("note-" + id)?.classList.add("focused-note");
  focusTimer = setTimeout(clear, 2500);
}

function goNoteCard(event) {
  const mark = event.target.closest("mark[data-notes]");
  if (!mark || !window.getSelection()?.isCollapsed) return;
  const ids = mark.dataset.notes.split(" ");
  const current = ids.findIndex((id) => $("note-" + id)?.classList.contains("focused-note"));
  const id = ids[(current + 1) % ids.length];
  const card = $("note-" + id);
  if (!card) return;
  if (card.closest("details")) $("closed-notes").open = true;
  emphasizeNote(id, noteMarks(id));
  const rail = $("notes-rail");
  if (narrowEditor.matches) {
    card.scrollIntoView({ block: "center", behavior: "smooth" });
  } else {
    // Scroll the sticky sidebar independently, keeping the sentence in view.
    const offset = card.getBoundingClientRect().top - rail.getBoundingClientRect().top;
    rail.scrollBy({ top: offset - Math.max(4, (rail.clientHeight - card.offsetHeight) / 2), behavior: "smooth" });
  }
}

function goNote(note) {
  let marks = noteMarks(note.id);
  // A multi-paragraph selection may be only partly visible in context lines.
  const visible = marks.map((mark) => mark.textContent).join("");
  if (state.view === "diff" && state.diff && !state.showUnchanged && !visible.includes(note.quote.trim())) {
    state.showUnchanged = true;
    $("show-unchanged").checked = true;
    renderDiff();
    marks = noteMarks(note.id);
  }
  // A line can appear both in a diff column and as the next card's context.
  const target = marks.find((mark) => mark.closest(".diff-text") && mark.textContent.trim())
    || marks.find((mark) => mark.textContent.trim()) || marks[0];
  if (!target) return;
  const block = target.closest(".change-block");
  if (block) selectChange(Number(block.id.slice("change-".length)));
  emphasizeNote(note.id, marks);
  target.scrollIntoView({ block: "center", behavior: "smooth" });
}

async function reloadReview() {
  if (!state.doc) return;
  const id = state.doc.id;
  const previous = state.history;
  const [updated, history] = await Promise.all([
    fetchDocument("snapshot/" + id),
    previous ? fetchDocument("snapshot/" + previous.id, id) : null,
  ]);
  if (state.doc?.id !== id) return;
  state.doc = updated;
  if (previous && state.history === previous) state.history = history;
  renderDocument();
}

async function setNoteState(note, nextState) {
  await request("/api/note-state", {}, { id: note.id, state: nextState });
  await reloadReview();
}

function selectable(node) {
  const parent = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
  return parent?.closest("[data-text-offset]");
}

function clearSelection() {
  state.selection = null;
  $("new-note").disabled = true;
}

function trackSelection() {
  if (state.editing) return;
  const selection = window.getSelection();
  clearSelection();
  if (!state.doc || !selection?.rangeCount || selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  const source = selectable(range.startContainer);
  const quote = range.toString();
  if (!source || selectable(range.endContainer) !== source || !quote.trim()) return;
  const prefix = document.createRange();
  prefix.selectNodeContents(source);
  prefix.setEnd(range.startContainer, range.startOffset);
  const start = Number(source.dataset.textOffset) + Array.from(prefix.toString()).length;
  state.selection = {
    version: state.doc.id,
    start,
    end: start + Array.from(quote).length,
    quote,
  };
  $("new-note").disabled = false;
}

function placeEditor() {
  const editor = $("note-editor");
  const slot = narrowEditor.matches && state.doc ? $("inline-editor-slot") : $("side-editor-slot");
  if (editor.parentElement !== slot) slot.append(editor);
  $("note-source").hidden = !state.editing || (!state.history && state.editing.version === state.doc?.id);
}

function focusEditor() {
  $("note-body").focus({ preventScroll: true });
  if (narrowEditor.matches && state.doc) {
    const editor = $("note-editor").getBoundingClientRect();
    const toolbar = document.querySelector(".reading-controls").offsetHeight;
    window.scrollTo({ top: editor.top + window.scrollY - toolbar - 8 });
  } else {
    $("notes-rail").scrollTop = 0;
  }
}

function openEditor(note) {
  if (state.editing) {
    focusEditor();
    return;
  }
  const active = note
    ? { id: note.id, version: note.version_id, quote: note.quote, body: note.body }
    : state.selection;
  if (!active) return;
  state.editing = {
    ...active,
    view: state.view,
    viewingVersion: state.doc.id,
    returnScroll: narrowEditor.matches ? window.scrollY : null,
  };
  $("note-title").textContent = note ? "编辑批注" : "添加批注";
  $("note-source").textContent = note?.original_name || state.doc.name;
  $("note-quote").textContent = active.quote;
  $("note-body").value = active.body || "";
  $("note-error").hidden = true;
  $("note-editor").hidden = false;
  $("notes-empty").hidden = true;
  message("");
  placeEditor();
  focusEditor();
  window.getSelection()?.removeAllRanges();
  clearSelection();
}

function closeEditor() {
  const editing = state.editing;
  state.editing = null;
  $("note-editor").hidden = true;
  $("notes-rail").hidden = !state.doc;
  $("notes-empty").hidden = Boolean((state.history || state.doc)?.notes.length);
  if (editing && editing.returnScroll !== null && editing.viewingVersion === state.doc?.id && editing.view === state.view) {
    requestAnimationFrame(() => window.scrollTo({ top: editing.returnScroll }));
  }
}

$("note-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.editing) return;
  const { id, version, start, end, quote } = state.editing;
  $("save-note").disabled = true;
  $("cancel-note").disabled = true;
  $("note-error").hidden = true;
  try {
    await request("/api/note", {}, { id, version, start, end, quote, body: $("note-body").value });
    if (version === state.doc?.id) state.history = null;
    closeEditor();
    await reloadReview();
  } catch (error) {
    if (state.editing) {
      $("note-error").textContent = error.message;
      $("note-error").hidden = false;
    } else {
      handle(error);
    }
  } finally {
    $("save-note").disabled = false;
    $("cancel-note").disabled = false;
  }
});

$("finish").addEventListener("click", async () => {
  $("finish").disabled = true;
  try {
    const result = await request("/api/review", {}, {
      version: state.doc.id, reviewed: !state.doc.reviewed,
    });
    await reloadReview();
    message(result.reviewed ? "已审版本已保存，可作为下一轮对照" : "本版已重新打开审阅");
  } catch (error) {
    handle(error);
  } finally {
    $("finish").disabled = false;
  }
});

$("baseline").addEventListener("change", () => {
  state.baseline = $("baseline").value;
  loadDiff().catch(handle);
});
$("note-scope").addEventListener("change", (event) => {
  const ref = event.target.value;
  $("closed-notes").open = false;
  if (ref) {
    state.baseline = ref;
    $("baseline").value = ref;
    loadDiff(true).catch(handle);
  } else {
    state.comparison += 1;
    state.history = null;
    renderNotes();
    if (state.diff) renderDiff();
  }
});
$("show-unchanged").addEventListener("change", (event) => {
  state.showUnchanged = event.target.checked;
  if (!state.diff) return;
  const anchor = window.scrollY > 100
    ? [...$("diff-blocks").querySelectorAll(".change-block")].find((card) => {
      const top = card.getBoundingClientRect().top;
      return top >= 0 && top < window.innerHeight;
    }) : null;
  const before = anchor?.getBoundingClientRect().top;
  renderDiff();
  if (anchor) window.scrollBy(0, $(anchor.id).getBoundingClientRect().top - before);
});
narrowEditor.addEventListener("change", placeEditor);
$("refresh").addEventListener("click", () => refreshFiles().catch(handle));
$("read-mode").addEventListener("click", () => showView("read"));
$("diff-mode").addEventListener("click", () => loadDiff().catch(handle));
$("previous-change").addEventListener("click", () => goChange(state.change - 1));
$("next-change").addEventListener("click", () => goChange(state.change + 1));
$("cancel-note").addEventListener("click", closeEditor);
$("new-note").addEventListener("pointerdown", (event) => event.preventDefault());
$("new-note").addEventListener("click", () => openEditor());
$("manuscript").addEventListener("click", goNoteCard);
$("diff-blocks").addEventListener("click", goNoteCard);
document.addEventListener("selectionchange", trackSelection);
refreshFiles(new URLSearchParams(location.search).get("file")).catch(handle);
