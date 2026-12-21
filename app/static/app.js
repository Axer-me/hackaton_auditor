const state = {
  report: null,
  demo: false,
  key: null,
  filter: "all",
  query: "",
  activeId: null,
  chosen: [],
  pdfUrls: new Map(),
};

const ROLE_SHORT = {
  application: "Заявка",
  calculation: "Кальк.",
  specification: "Постановка",
  report: "Отчёт",
};

const $ = (id) => document.getElementById(id);

$("demo-button").addEventListener("click", loadDemo);
$("upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (state.chosen.length) upload(state.chosen);
});
$("file-input").addEventListener("change", (event) => setFiles([...event.target.files]));
$("search").addEventListener("input", (event) => {
  state.query = event.target.value.trim().toLowerCase();
  renderFindings();
});
$("print-button").addEventListener("click", () => window.print());

const drop = $("drop");
["dragenter", "dragover"].forEach((name) => drop.addEventListener(name, (event) => {
  event.preventDefault();
  drop.classList.add("over");
}));
["dragleave", "drop"].forEach((name) => drop.addEventListener(name, (event) => {
  event.preventDefault();
  drop.classList.remove("over");
}));
drop.addEventListener("drop", (event) => setFiles([...event.dataTransfer.files]));

async function loadUploadLimits() {
  try {
    const response = await fetch("/api/upload/limits");
    if (!response.ok) throw new Error("limits");
    const limits = await response.json();
    const mib = (bytes) => new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(bytes / 1048576);
    $("upload-limits").textContent = `До ${limits.max_files} файлов; до ${mib(limits.max_file_bytes)} МиБ на файл и ${mib(limits.max_total_bytes)} МиБ на комплект. Имена должны быть уникальными без учёта регистра.`;
  } catch (_error) {
    $("upload-limits").textContent = "Лимиты загрузки недоступны. Сервер проверит размер комплекта. Имена файлов должны быть уникальными.";
  }
}

loadUploadLimits();

function setFiles(files) {
  state.chosen = files;
  $("file-list").innerHTML = files.map((file) => `<li>${esc(file.name)}</li>`).join("");
  $("check-button").disabled = files.length === 0;
}

async function loadDemo() {
  await run("/api/audit/demo", { method: "GET" }, true);
}

async function upload(files) {
  const body = new FormData();
  files.forEach((file) => body.append("files", file));
  await run("/api/audit", { method: "POST", body }, false, files);
}

async function run(url, options, demo, uploadedFiles = []) {
  setBusy(true);
  hideBanner();
  try {
    const response = await fetch(url, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Не удалось проверить комплект");
    // Retain links for the displayed report until a successful replacement.
    for (const url of state.pdfUrls.values()) URL.revokeObjectURL(url);
    state.pdfUrls.clear();
    for (const file of uploadedFiles) {
      if (/\.pdf$/i.test(file.name)) state.pdfUrls.set(file.name, URL.createObjectURL(file));
    }
    state.report = payload;
    state.demo = demo;
    state.filter = "all";
    state.query = "";
    $("search").value = "";
    state.activeId = (payload.findings.find((item) => item.severity === "critical") || payload.findings[0] || {}).id || null;
    state.key = null;
    render();
    if (demo) loadKey();
  } catch (error) {
    showBanner(error.message);
  } finally {
    setBusy(false);
  }
}

async function loadKey() {
  try {
    const response = await fetch("/api/demo/key");
    if (!response.ok) return;
    state.key = await response.json();
    renderRecall();
  } catch (_error) {
    /* сверка с эталоном необязательна */
  }
}

function render() {
  const report = state.report;
  if (!report) return;
  $("heading").textContent = report.title;
  $("lede").textContent = "Ниже места, где документы расходятся. У каждого замечания есть фрагмент, по которому его можно проверить.";
  $("print-button").hidden = false;
  renderCoverage();
  renderStats();
  renderToolbar();
  renderFindings();
  renderTasks();
  renderExpenses();
  renderDocuments();
  renderRecall();
}

function renderCoverage() {
  const coverage = state.report.coverage;
  const host = $("coverage");
  if (!coverage) {
    host.innerHTML = `<section class="panel"><h2>Охват проверки</h2><p>Данные об охвате недоступны. Отсутствие замечаний не подтверждает полноту или правильность комплекта.</p></section>`;
    return;
  }
  const count = (value) => Number.isInteger(value) && value >= 0 ? value : "неизвестно";
  const limitations = Array.isArray(coverage.limitations) ? coverage.limitations : [];
  host.innerHTML = `<section class="panel"><h2>Охват проверки</h2><p>Страниц всего: ${esc(count(coverage.pages_total))}. Прочитано: ${esc(count(coverage.pages_read))}. Не прочитано: ${esc(count(coverage.pages_unread))}.</p>${limitations.length ? `<ul>${limitations.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}<p class="hint">Отсутствие замечаний не подтверждает правильность комплекта. Непрочитанные страницы и ограничения требуют ручной проверки. Ссылки на загруженные PDF открывают локальную копию в браузере и действуют до обновления страницы или замены отчёта.</p></section>`;
  host.insertAdjacentHTML("beforeend", renderAssessments());
  host.insertAdjacentHTML("beforeend", renderFinancialLinks());
}

function renderAssessments() {
  const rows = state.report.requirement_assessments || [];
  if (!rows.length) return "";
  return `<section class="panel">
    <h2>Выполнение ТЗ и риски результата</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Требование</th><th>По ТЗ</th><th>Пригодность результата</th></tr></thead>
      <tbody>${rows.map((row) => `<tr>
        <td>${esc(row.requirement)}
          <details><summary>Основание</summary>${row.locations.map(quote).join("")}</details>
        </td>
        <td><strong>${esc(row.status_label)}</strong><br>${esc(row.compliance_reason)}</td>
        <td><strong>${esc(row.risk_label)}</strong><br>${esc(row.risk_reason)}</td>
      </tr>`).join("")}</tbody>
    </table></div>
  </section>`;
}

function renderFinancialLinks() {
  const checks = state.report.financial_checks || [];
  if (!checks.length) return "";
  return `<section class="panel"><h2>Подтверждения финансовых строк</h2><p class="hint">Связь по реквизитам помогает открыть нужное приложение. Правильность суммы и полнота подтверждений проверяются отдельно.</p>${checks.map((check) => `<details><summary>${esc(check.document)} — строк ${esc(check.rows)}, первичных документов ${esc(check.primary_documents)}</summary><div class="table-scroll"><table><thead><tr><th>Строка</th><th>Услуга</th><th>Связано</th><th>Страницы подтверждений</th></tr></thead><tbody>${check.links.map((row) => `<tr><td>${esc(row.row)}</td><td>${esc(row.name)}</td><td>${esc(row.matched)} из ${esc(row.references)}</td><td>${row.primary_pages.map((page) => documentLink(check.document, page)).join("<br>") || "Требуется ручная сверка"}</td></tr>`).join("")}</tbody></table></div></details>`).join("")}</section>`;
}

function documentLink(name, page) {
  const pageNumber = Number(page);
  const pageSuffix = Number.isInteger(pageNumber) && pageNumber > 0 ? `#page=${pageNumber}` : "";
  const label = `${esc(name)}${pageSuffix ? ` · стр. ${pageNumber}` : ""}`;
  if (state.demo) return `<a href="/api/demo/file/${encodeURIComponent(name)}${pageSuffix}" target="_blank" rel="noopener">${label}</a>`;
  const url = state.pdfUrls.get(name);
  return url ? `<a href="${esc(url)}${pageSuffix}" target="_blank" rel="noopener">${label}</a>` : label;
}

window.addEventListener("beforeunload", () => {
  for (const url of state.pdfUrls.values()) URL.revokeObjectURL(url);
});

function renderStats() {
  const summary = state.report.summary;
  const cards = [
    ["critical", summary.critical, "критичных"],
    ["warning", summary.warning, "важных"],
    ["info", summary.info, "заметок"],
    ["", money(summary.amount_gap), "наибольший разрыв"],
  ];
  $("stats").hidden = false;
  $("stats").innerHTML = cards.map(([kind, value, label]) =>
    `<article class="stat ${kind}"><b>${esc(value)}</b><span>${esc(label)}</span></article>`
  ).join("");
}

function renderToolbar() {
  $("toolbar").hidden = false;
  const counts = { all: state.report.findings.length };
  for (const finding of state.report.findings) counts[finding.severity] = (counts[finding.severity] || 0) + 1;
  const items = [
    ["all", "Все"],
    ["critical", "Критично"],
    ["warning", "Важно"],
    ["info", "Заметки"],
  ];
  $("filters").innerHTML = items.map(([id, label]) =>
    `<button type="button" data-filter="${id}" aria-pressed="${state.filter === id}">${label} ${counts[id] || 0}</button>`
  ).join("");
  $("filters").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = button.dataset.filter;
      renderToolbar();
      renderFindings();
    });
  });
}

function visibleFindings() {
  return state.report.findings.filter((finding) => {
    if (state.filter !== "all" && finding.severity !== state.filter) return false;
    if (!state.query) return true;
    const blob = `${finding.title} ${finding.explanation} ${finding.item_id || ""} ${finding.locations.map((item) => item.document).join(" ")}`.toLowerCase();
    return blob.includes(state.query);
  });
}

function renderFindings() {
  const findings = visibleFindings();
  const host = $("findings");
  if (!state.report.findings.length) {
    host.innerHTML = `<div class="empty"><strong>В прочитанной части замечаний не найдено</strong><p>Это не заключение о правильности комплекта. Проверьте охват и ограничения выше; откройте непрочитанные страницы, итог, часы и состав работ вручную.</p></div>`;
    return;
  }
  if (!findings.length) {
    host.innerHTML = `<div class="empty"><strong>По этому фильтру пусто</strong><p>Снимите фильтр или измените запрос.</p></div>`;
    return;
  }
  const groups = [
    ["critical", "Критично"],
    ["warning", "Важно проверить"],
    ["info", "Заметки"],
  ];
  host.innerHTML = groups.map(([severity, title]) => {
    const rows = findings.filter((finding) => finding.severity === severity);
    if (!rows.length) return "";
    return `<section class="group"><h2>${title}</h2>${rows.map(findingCard).join("")}</section>`;
  }).join("");
  host.querySelectorAll("[data-open]").forEach((button) => {
    button.addEventListener("click", () => {
      state.activeId = state.activeId === button.dataset.open ? null : button.dataset.open;
      renderFindings();
    });
  });
}

function findingCard(finding) {
  const open = finding.id === state.activeId;
  const quotes = open ? `<div class="quotes">${finding.locations.map(quote).join("") || "<p>Фрагмент не выделен.</p>"}</div>` : "";
  return `<article class="finding ${finding.severity} ${open ? "active" : ""}" id="${finding.id}">
    <div class="finding-head">
      <div class="tags"><span class="tag sev">${esc(finding.severity_label)}</span><span class="tag">${esc(finding.type_label)}</span></div>
      <span class="conf">уверенность ${Math.round(finding.confidence * 100)}%</span>
    </div>
    <h3>${esc(finding.title)}</h3>
    <p class="explain">${esc(finding.explanation)}</p>
    ${scoreLine(finding)}
    ${judgmentLine(finding)}
    <p class="advice">${esc(finding.recommendation)}</p>
    <button class="toggle" type="button" data-open="${finding.id}">${open ? "Скрыть основание" : "Показать основание"}</button>
    ${quotes}
  </article>`;
}

function scoreLine(finding) {
  const bits = [];
  if (finding.lexical_score != null) bits.push(`близость слов ${Math.round(finding.lexical_score)} из 100`);
  if (finding.semantic_score != null) bits.push(`смысловая близость ${Math.round(finding.semantic_score)} из 100`);
  return bits.length ? `<p class="explain">${esc(bits.join(", "))}.</p>` : "";
}

function judgmentLine(finding) {
  const quotes = (finding.quotes || []).map((item) => `<blockquote>${esc(item)}</blockquote>`).join("");
  if (!finding.judgment && !quotes) return "";
  const labels = {
    same: "Похоже, одно и то же. Это не окончательное решение и не критичное замечание.",
    different: "Похоже, это не одно и то же. Это не окончательное решение и не критичное замечание.",
  };
  const text = labels[finding.judgment] || "";
  return `${text ? `<p class="advice">${esc(text)}</p>` : ""}${quotes}`;
}

function quote(location) {
  const file = ` · ${documentLink(location.document, location.page)}`;
  return `<div class="quote"><div class="src">${esc(location.role_label || "Документ")}${file}</div><p>${esc(location.label)}. ${esc(location.excerpt || "")}</p></div>`;
}

function renderTasks() {
  const tasks = state.report.tasks || [];
  if (!tasks.length) {
    $("tasks").innerHTML = "";
    return;
  }
  const rows = tasks.map((task) => {
    const bad = task.finding_ids.length;
    const presence = ["application", "calculation", "specification", "report"]
      .map((role) => task.presence[role] ? ROLE_SHORT[role] : "·")
      .join(" ");
    return `<tr class="clickable" data-task="${esc(task.item_id || "")}">
      <td>${esc(task.item_id || "—")}</td>
      <td>${esc(task.title)}</td>
      <td class="presence">${esc(presence)}</td>
      <td>${esc(task.hours.calculation || task.hours.application || "—")}</td>
      <td>${esc(task.hours.report || "—")}</td>
      <td>${esc(task.costs.calculation || "—")}</td>
      <td>${esc(task.costs.report || "—")}</td>
      <td><span class="status ${bad ? "bad" : ""}">${bad ? bad + " замеч." : "без замечаний"}</span></td>
    </tr>`;
  }).join("");
  $("tasks").innerHTML = `<section class="panel"><h2>Реестр задач</h2><p class="hint">Колонка состава: заявка, калькуляция, постановка, отчёт. Точка означает, что задачи в документе нет. Небольшое отличие формулировки само по себе замечанием не считается.</p><div class="table-wrap"><table><thead><tr><th>Код</th><th>Работа</th><th>Где есть</th><th>Часы, исход</th><th>Часы, отчёт</th><th>Сумма, кальк.</th><th>Сумма, отчёт</th><th></th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
  $("tasks").querySelectorAll("[data-task]").forEach((row) => {
    row.addEventListener("click", () => focusTask(row.dataset.task));
  });
}

function focusTask(itemId) {
  const finding = state.report.findings.find((item) => item.item_id === itemId);
  if (!finding) return;
  state.filter = "all";
  state.activeId = finding.id;
  renderToolbar();
  renderFindings();
  document.getElementById(finding.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderExpenses() {
  const rows = state.report.expenses || [];
  if (!rows.length) {
    $("expenses").innerHTML = "";
    return;
  }
  const body = rows.map((row) => `<tr>
    <td>${esc(row.name)}</td>
    <td>${esc(money(row.amount))}</td>
    <td>${esc(row.proof || "нет")}</td>
    <td>${esc(row.approved_match || "нет в калькуляции")}</td>
    <td>${row.evidence_amount == null ? "—" : esc(money(row.evidence_amount))}</td>
  </tr>`).join("");
  $("expenses").innerHTML = `<section class="panel"><h2>Расходы</h2><p class="hint">Статья сопоставлена с согласованным перечнем по смыслу, а не по точному совпадению слов. Сумма из файла читается, если в нём есть текстовый слой или доступен локальный OCR.</p><div class="table-wrap"><table><thead><tr><th>Статья</th><th>В таблице</th><th>Файл</th><th>Статья калькуляции</th><th>В документе</th></tr></thead><tbody>${body}</tbody></table></div></section>`;
}

function renderDocuments() {
  const docs = state.report.documents || [];
  const layers = state.report.layers || {};
  const watched = layers.llm_gray_total ? ` Модель посмотрела ${layers.llm_calls} из ${layers.llm_gray_total}.` : "";
  const status = `Правила: включены. Эмбеддинги: ${layers.embeddings ? "включены" : "выключены"}. Языковая модель: ${layers.llm ? "включена" : "выключена"}.${watched}`;
  $("documents").innerHTML = `<section class="panel"><h2>Что прочитано</h2><p class="hint">${esc(status)} ${esc((state.report.engine.checks || []).join(" · "))}</p>${docs.map(documentCard).join("")}</section>`;
}

function documentCard(doc) {
  const link = documentLink(doc.name, 1);
  const ids = [...(doc.application_numbers || []), ...(doc.contract_numbers || [])].join(", ");
  const preview = (doc.paragraphs || []).slice(0, 4).join("\n");
  const table = (doc.tables || [])[0];
  const tableText = table ? [table.headers.join(" | "), ...table.rows.slice(0, 6).map((row) => row.join(" | "))].join("\n") : "";
  return `<details class="doc"><summary><span>${link}</span><span class="role">${esc(doc.role_label)}</span></summary><p class="hint">${esc(ids || doc.error || "Реквизиты заявки и договора в файле не найдены")}</p>${preview ? `<pre>${esc(preview)}</pre>` : ""}${tableText ? `<pre>${esc(tableText)}</pre>` : ""}</details>`;
}

function renderRecall() {
  const host = $("recall");
  if (!state.demo || !state.key || !state.report) {
    host.hidden = true;
    return;
  }
  const issues = state.key.issues || [];
  const rows = issues.map((issue) => {
    const hit = state.report.findings.some((finding) => covers(finding, issue));
    const label = issue.note || issue.id;
    return `<span class="pill ${hit ? "hit" : "miss"}">${hit ? "найдено" : "не найдено"} · ${esc(label)}</span>`;
  });
  const found = issues.filter((issue) => state.report.findings.some((finding) => covers(finding, issue))).length;
  host.hidden = false;
  host.innerHTML = `<strong>Эталон демонстрационного комплекта: ${found} из ${issues.length}</strong><p>${esc(state.key.note || "")}</p><div class="recall-list">${rows.join("")}</div>`;
}

function covers(finding, issue) {
  if (finding.type !== issue.type) return false;
  if (issue.item_id && finding.item_id !== issue.item_id) return false;
  if (issue.field && finding.field !== issue.field) return false;
  if (issue.contains) {
    const blob = `${finding.title} ${finding.explanation}`.toLowerCase();
    if (!blob.includes(String(issue.contains).toLowerCase())) return false;
  }
  return true;
}

function money(value) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(Math.round(Number(value))) + " ₽";
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[char]));
}

function showBanner(text) {
  const banner = $("banner");
  banner.hidden = false;
  banner.textContent = text;
}

function hideBanner() {
  $("banner").hidden = true;
}

function setBusy(busy) {
  $("demo-button").disabled = busy;
  $("check-button").disabled = busy || state.chosen.length === 0;
  if (busy) $("demo-button").textContent = "Проверяем…";
  else $("demo-button").textContent = "Открыть демонстрационный комплект";
}
