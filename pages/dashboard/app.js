const bridge = window.AstrBotPluginPage;
const $ = id => document.getElementById(id);
let data = null, settings = null, selectedMember = null, pendingRice = null, achievementMembers = [], achievementDefinitions = [];
const number = n => Number(n).toLocaleString("zh-TW");

function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").className = error ? "error" : "";
  $("notice").hidden = !message;
}
function check(result) {
  if (result?.success === false) throw new Error(result.error || "操作失敗");
  return result;
}
async function busy(button, job) {
  button.disabled = true;
  try { await job(); } catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
}
function tab(name) {
  document.querySelectorAll(".panel").forEach(el => { el.hidden = el.id !== name; });
  document.querySelectorAll("[data-tab]").forEach(el => el.setAttribute("aria-selected", String(el.dataset.tab === name)));
}
function cell(row, value, detail) {
  const td = document.createElement("td"); td.textContent = String(value ?? "—");
  if (detail) { const small = document.createElement("small"); small.textContent = detail; td.append(small); }
  row.append(td); return td;
}
function rows(id, items, count, render) {
  const body = $(id); body.replaceChildren();
  if (!items.length) { const tr = document.createElement("tr"), td = cell(tr, "目前沒有紀錄"); td.colSpan = count; td.className = "empty"; body.append(tr); return; }
  for (const item of items) { const tr = document.createElement("tr"); render(tr, item); body.append(tr); }
}
function sorted(items, select) {
  const [key, direction] = $(select).value.split(":");
  return [...items].sort((a, b) => (typeof a[key] === "number" ? a[key] - b[key] : String(a[key] ?? "").localeCompare(String(b[key] ?? ""), "zh-TW")) * (direction === "desc" ? -1 : 1));
}
function renderMembers() {
  const q = $("memberSearch").value.toLowerCase();
  rows("membersBody", sorted(data.members.filter(m => `${m.username} ${m.user_id}`.toLowerCase().includes(q)), "memberSort"), 5, (tr, m) => {
    cell(tr, m.username, m.user_id); cell(tr, number(m.coins)); cell(tr, `${m.total_days} 天／${m.streak_days} 天`); cell(tr, m.last_checkin_date || "尚未簽到");
    const td = cell(tr, ""), button = document.createElement("button"); button.textContent = "調整白飯";
    button.addEventListener("click", () => { selectedMember = m; pendingRice = null; $("riceIdentity").textContent = `${m.username} · ${m.user_id} · 目前 ${number(m.coins)} 白飯`; $("riceDelta").value = ""; $("riceError").textContent = ""; $("riceDialog").showModal(); }); td.append(button);
  });
}
function renderRecords() {
  const q = $("recordSearch").value.toLowerCase();
  rows("recordsBody", sorted(data.records.filter(r => `${r.date_key} ${r.username} ${r.user_id}`.toLowerCase().includes(q)), "recordSort"), 4, (tr, r) => {
    cell(tr, r.date_key); cell(tr, r.username, r.user_id); cell(tr, `+${r.coins_reward}`); cell(tr, `+${Number(r.affection_reward).toFixed(2)}`);
  });
}
function renderData() {
  $("memberCount").textContent = number(data.members.length); $("todayCount").textContent = number(data.today_count);
  $("sourceBadge").textContent = data.source === "自己" ? "獨立好感度" : "搭配 Favour Ultra";
  $("sourceText").textContent = data.source === "自己" ? "由朋友卡管理自己的好感度餘額。" : "沿用 Favour Ultra 主資料，簽到與購買都寫入同一來源。";
  const quota = data.image_quota;
  $("quotaStatus").textContent = !quota?.enabled ? "生圖額度連動尚未啟用。" : !quota.connected ? "通用生圖插件未連線或版本不相容。" : quota.daily_limit_enabled ? `已連接通用生圖 · 每日基本額度 ${quota.daily_limit} 張；購買額度限當日，依 ${quota.timezone} 午夜換日。` : "已連接通用生圖 · 每日額度限制未啟用。";
  renderMembers(); renderRecords();
  rows("operationsBody", sorted(data.operations, "operationSort"), 5, (tr, r) => { cell(tr, r.created_at.replace("T", " ")); cell(tr, r.user_id); cell(tr, r.kind === "rice" ? "白飯調整" : r.kind === "quota" ? "購買生圖額度" : "購買好感度"); cell(tr, `${r.rice_delta > 0 ? "+" : ""}${r.rice_delta}`); cell(tr, `+${Number(r.affection_delta).toFixed(2)}`); });
  $("drafts").replaceChildren();
  for (const draft of data.backgrounds) {
    const form = document.createElement("form"); form.className = "draft";
    const nameLabel = document.createElement("label"); nameLabel.textContent = "商品名稱"; const name = document.createElement("input"); name.value = draft.name; name.maxLength = 80; name.required = true; nameLabel.append(name);
    const priceLabel = document.createElement("label"); priceLabel.textContent = "預定價格（白飯）"; const price = document.createElement("input"); price.type = "number"; price.min = 0; price.max = 1000000; price.step = 1; price.value = draft.price; price.required = true; priceLabel.append(price);
    const button = document.createElement("button"); button.textContent = "儲存草稿"; button.type = "submit";
    const hint = document.createElement("small"); hint.textContent = `已上傳 ${draft.filename} · 草稿，尚未開放購買`;
    form.append(nameLabel, priceLabel, button, hint);
    form.addEventListener("submit", event => { event.preventDefault(); busy(button, async () => { check(await bridge.apiPost("background/update", {id: draft.id, name: name.value, price: Number(price.value)})); notice("背景商品草稿已儲存，沒有上架或套用。"); await loadData(); }); });
    $("drafts").append(form);
  }
}
function renderFields(target, groups) {
  $(target).replaceChildren();
  for (const group of groups) for (const [key, spec] of Object.entries(settings.schema[group].items)) {
    const label = document.createElement("label"); label.className = "field"; label.textContent = spec.description;
    let input;
    if (spec.options?.length) { input = document.createElement("select"); input.multiple = spec.type === "list"; for (const value of spec.options) { const option = document.createElement("option"); option.value = value; option.textContent = value; input.append(option); } }
    else if (spec.type === "text") input = document.createElement("textarea");
    else { input = document.createElement("input"); input.type = spec.type === "bool" ? "checkbox" : ["int", "float"].includes(spec.type) ? "number" : "text"; }
    input.dataset.group = group; input.dataset.key = key; input.dataset.kind = spec.type;
    const value = settings.values[group][key];
    if (spec.type === "bool") input.checked = value;
    else if (spec.type === "list") for (const option of input.options) option.selected = value.includes(option.value);
    else input.value = value ?? "";
    if (spec.slider) { input.min = spec.slider.min; input.max = spec.slider.max; input.step = spec.slider.step; }
    if (["int", "float"].includes(spec.type)) input.required = true;
    label.append(input);
    if (spec.hint) { const hint = document.createElement("small"); hint.textContent = spec.hint; label.append(hint); }
    $(target).append(label);
  }
}
async function loadAchievements() {
  const result = check(await bridge.apiGet("achievements"));
  const selected = $("achievementKind").value;
  achievementMembers = result.members; achievementDefinitions = result.definitions;
  $("achievementKind").replaceChildren();
  for (const definition of achievementDefinitions) {
    const option = document.createElement("option"); option.value = definition.id; option.textContent = definition.name;
    $("achievementKind").append(option);
  }
  if (achievementDefinitions.some(d => d.id === selected)) $("achievementKind").value = selected;
  $("achievementUsers").replaceChildren();
  for (const member of achievementMembers) {
    const option = document.createElement("option"); option.value = member.user_id; option.label = member.username;
    $("achievementUsers").append(option);
  }
  renderAchievements();
}
function renderAchievements() {
  const definition = achievementDefinitions.find(d => d.id === $("achievementKind").value);
  $("achievementForm").hidden = !definition || definition.editor === "readonly";
  $("achievementName").textContent = definition?.name ?? "尚無成就";
  $("achievementDescription").textContent = definition?.description ?? "";
  $("achievementRule").textContent = definition?.rule ?? "";
  $("achievementImage").hidden = !definition?.image;
  $("achievementImage").src = definition?.image || "";
  $("achievementImage").alt = definition?.name || "";
  const search = $("achievementSearch").value.toLowerCase(), filter = $("achievementFilter").value;
  rows("achievementsBody", definition ? achievementMembers.filter(member => {
    const state = member.achievements[definition.id];
    return `${member.username} ${member.user_id}`.toLowerCase().includes(search) &&
      (filter === "all" || state.unlocked === (filter === "unlocked"));
  }) : [], 4, (tr, member) => {
    const state = member.achievements[definition.id];
    cell(tr, member.username, member.user_id);
    cell(tr, definition.editor === "boolean" ? (state.value ? "已授予" : "未授予") : `${number(state.value)}／${number(definition.threshold)} ${definition.unit}`);
    cell(tr, state.unlocked ? definition.permanent ? "永久持有" : "已取得" : "未取得");
    const td = cell(tr, "");
    if (definition.editor === "readonly") { td.textContent = "由來源管理"; return; }
    const button = document.createElement("button"); button.textContent = "調整進度";
    button.addEventListener("click", () => { $("achievementUser").value = member.user_id; updateAchievementEditor(); $("achievementForm").scrollIntoView({block:"center"}); }); td.append(button);
  });
  updateAchievementEditor();
}
function updateAchievementEditor() {
  const definition = achievementDefinitions.find(d => d.id === $("achievementKind").value);
  if (!definition) return;
  const member = achievementMembers.find(m => m.user_id === $("achievementUser").value.trim());
  const state = member?.achievements[definition.id];
  $("achievementBooleanField").hidden = definition.editor !== "boolean";
  $("achievementNumberField").hidden = definition.editor !== "number";
  $("achievementValue").required = definition.editor === "number";
  $("achievementValue").max = definition.threshold;
  $("achievementValue").value = Math.min(definition.threshold, state?.value ?? 0);
  $("achievementBoolean").value = String(Boolean(state?.value));
  $("achievementHint").textContent = `${definition.rule}${definition.permanent ? "；已取得後永久保留。" : ""}`;
}
$("achievementKind").addEventListener("change", renderAchievements);
$("achievementSearch").addEventListener("input", renderAchievements);
$("achievementFilter").addEventListener("change", renderAchievements);
$("achievementUser").addEventListener("input", updateAchievementEditor);
$("achievementForm").addEventListener("submit", event => {
  event.preventDefault();
  const definition = achievementDefinitions.find(d => d.id === $("achievementKind").value);
  const body = {user_id: $("achievementUser").value.trim(), achievement: definition.id,
    value: definition.editor === "boolean" ? $("achievementBoolean").value === "true" : Number($("achievementValue").value)};
  busy(event.submitter, async () => {
    check(await bridge.apiPost("achievements/member", body));
    notice("進度已儲存，已依規則更新成就狀態。"); await loadAchievements();
  });
});
async function loadData() { data = check(await bridge.apiGet("manager")); renderData(); }
async function loadSettings() { settings = check(await bridge.apiGet("settings")); renderFields("generalFields", ["general"]); renderFields("basicFields", ["checkin_basic"]); renderFields("shopFields", ["checkin_shop", "checkin_omnidraw"]); }
async function refresh() {
  const results = await Promise.allSettled([loadData(), loadSettings(), loadAchievements()]);
  const errors = results.filter(r => r.status === "rejected").map(r => r.reason.message);
  if (errors.length) notice(errors.join("；"), true);
}
async function saveForm(form, button) {
  const groups = {};
  for (const input of form.querySelectorAll("[data-key]")) {
    const {group, key, kind} = input.dataset;
    const value = kind === "bool" ? input.checked : kind === "list" ? [...input.selectedOptions].map(o => o.value) : ["int", "float"].includes(kind) ? Number(input.value) : input.value;
    if (JSON.stringify(value) !== JSON.stringify(settings.values[group][key])) (groups[group] ??= {})[key] = value;
  }
  if (!Object.keys(groups).length) { notice("目前沒有設定變更。"); return; }
  await busy(button, async () => { check(await bridge.apiPost("settings/update", {groups})); notice("設定已儲存並套用。"); await refresh(); });
}

document.querySelectorAll("[data-tab]").forEach(button => button.addEventListener("click", () => tab(button.dataset.tab)));
document.querySelectorAll("[data-go]").forEach(button => button.addEventListener("click", () => tab(button.dataset.go)));
$("memberSearch").addEventListener("input", () => data && renderMembers()); $("recordSearch").addEventListener("input", () => data && renderRecords());
for (const id of ["memberSort", "recordSort", "operationSort"]) $(id).addEventListener("change", () => data && renderData());
$("cancelRice").addEventListener("click", () => $("riceDialog").close());
$("refresh").addEventListener("click", event => busy(event.currentTarget, refresh));
for (const id of ["settingsForm", "shopForm"]) $(id).addEventListener("submit", event => { event.preventDefault(); saveForm(event.currentTarget, event.submitter); });
$("riceForm").addEventListener("submit", async event => {
  event.preventDefault(); const button = event.submitter, delta = Number($("riceDelta").value), signature = `${selectedMember.user_id}:${delta}`;
  if (!pendingRice || pendingRice.signature !== signature) pendingRice = {signature, request_id: crypto.randomUUID()};
  button.disabled = true;
  try { const result = check(await bridge.apiPost("rice/update", {user_id: selectedMember.user_id, delta, request_id: pendingRice.request_id})); notice(`白飯調整完成，目前餘額 ${number(result.coins)}。`); pendingRice = null; $("riceDialog").close(); await loadData(); }
  catch (error) { $("riceError").textContent = error.message; }
  finally { button.disabled = false; }
});
$("uploadForm").addEventListener("submit", event => { event.preventDefault(); busy(event.submitter, async () => {
  const file = $("backgroundFile").files[0]; if (!file || file.size > 5 * 1024 * 1024) throw new Error("請選擇 5 MB 以下的背景圖片。");
  check(await bridge.upload("background/upload", file)); $("uploadForm").reset(); notice("背景已存為草稿，請填寫商品名稱與預定價格。"); await loadData();
}); });
$("export").addEventListener("click", event => busy(event.currentTarget, async () => { await bridge.download("data-export", {}, "friend-card-backup.json"); notice("資料備份已下載。"); }));

if (!bridge) notice("請從 AstrBot 插件列表開啟「朋友卡管理」，以取得登入與管理連線。", true);
else {
  await bridge.ready();
  bridge.onContext(context => { document.documentElement.dataset.theme = context.isDark ? "dark" : "light"; });
  await refresh();
}
