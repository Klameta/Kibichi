"use strict";

const signals = [
  {
    id: "112-26041",
    channel: "call",
    title: "Сблъсък с пострадал",
    category: "Пътнотранспортно произшествие",
    received: "10:42:18",
    place: "бул. „Цариградско шосе“, София",
    state: "Нуждае се от уточняване",
    summary: "Обаждащият съобщава за сблъсък между два автомобила и възможно пострадало лице. Адресът е посочен ориентировъчно.",
    facts: [
      { label: "Канал", value: "Гласово обаждане към 112" },
      { label: "Представяне", value: "Името не е уточнено", note: "Не е условие за преценка на спешността." },
      { label: "Посочено място", value: "бул. „Цариградско шосе“, посока център", flagged: true, note: "Липсва номер или близък ориентир." },
      { label: "Мрежова зона", value: "София, източен сектор", note: "Симулация на приблизителна зона; не е GPS координата." },
      { label: "Съдържание на разговора", value: "Частично неясно заради прекъсвания", note: "Качество на връзката; не показва достоверност." },
      { label: "Околни условия", value: "Не са потвърдени", note: "Уточнява се в разговора, без да се забавя реакцията." }
    ],
    reviewNote: "Има конкретна липса в описанието на мястото. Уточни близък ориентир/посока, когато е възможно; предай спешната информация по обичайния ред.",
    prompts: ["Точен участък, посока и близък ориентир", "Колко са автомобилите и има ли видими пострадали", "Има ли непосредствена опасност за движението"]
  },
  {
    id: "APP-26017",
    channel: "app",
    title: "Дим в парк",
    category: "Пожар / задимяване",
    received: "10:39:06",
    place: "Южен парк, София",
    state: "Нуждае се от уточняване",
    summary: "Потребителят подава сигнал за дим в близост до алея. Наличните координати в демо записа са приблизителни.",
    facts: [
      { label: "Канал", value: "Мобилно приложение (демо)" },
      { label: "Регистрация", value: "Регистриран профил (симулирано)", note: "Регистрацията не доказва кой подава сигнала." },
      { label: "Категория", value: "Пожар / задимяване" },
      { label: "Посочено място", value: "Южен парк, алея до езерото" },
      { label: "Устройство / мрежова зона", value: "Около 430 m от посоченото място", flagged: true, note: "Разминаване в примерните координати; точността не е проверена." },
      { label: "Контекст на района", value: "Парк и жилищни улици наблизо", note: "Само контекст за ориентация, не индикатор за достоверност." }
    ],
    reviewNote: "Разликата между заявеното и симулираното местоположение подлежи на уточняване. Координатите са приблизителни и не трябва да се приемат като потвърждение.",
    prompts: ["Коя алея, вход или забележим ориентир", "Вижда ли се пламък или само дим", "Има ли хора в непосредствена опасност"]
  },
  {
    id: "112-26038",
    channel: "call",
    title: "Медицинска помощ",
    category: "Медицински случай",
    received: "10:34:51",
    place: "ж.к. „Младост 1“, София",
    state: "Прегледан",
    reviewed: true,
    summary: "Обаждащият съобщава за човек, на когото му е прилошало. Подаден е квартал, но не и адрес.",
    facts: [
      { label: "Канал", value: "Гласово обаждане към 112" },
      { label: "Представяне", value: "Не е записано в примерния случай" },
      { label: "Посочено място", value: "ж.к. „Младост 1“", flagged: true, note: "Нужен е адрес, вход или близък ориентир." },
      { label: "Мрежова зона", value: "София, югоизточен сектор", note: "Симулация на приблизителна зона." },
      { label: "Съдържание на разговора", value: "Няма автоматичен анализ на гласа", note: "Не се правят изводи за стрес, самоличност или ИИ." },
      { label: "Околни условия", value: "Не са посочени" }
    ],
    reviewNote: "Недостатъчно точно място е практическа празнина за уточняване, не основание за отхвърляне. Следвай установения ред за приемане и предаване.",
    prompts: ["Точен адрес, блок и вход", "Състояние на човека и непосредствен риск", "Обратен контакт, ако връзката прекъсне"]
  }
];

const state = {
  filter: "all",
  selectedId: signals[1].id,
  reviewedIds: new Set(signals.filter((signal) => signal.reviewed).map((signal) => signal.id))
};

const listElement = document.querySelector("#signal-list");
const detailElement = document.querySelector("#detail-panel");
const countElement = document.querySelector("#signal-count");
const toastElement = document.querySelector("#toast");
let toastTimer;

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[character]);
}

function visibleSignals() {
  return state.filter === "all" ? signals : signals.filter((signal) => signal.channel === state.filter);
}

function renderQueue() {
  const visible = visibleSignals();
  countElement.textContent = String(signals.length);
  listElement.innerHTML = "";

  if (!visible.length) {
    listElement.innerHTML = '<p class="empty-state">Няма примерни сигнали в този канал.</p>';
    return;
  }

  visible.forEach((signal) => {
    const reviewed = state.reviewedIds.has(signal.id);
    const card = document.createElement("button");
    card.type = "button";
    card.className = `signal-card${signal.id === state.selectedId ? " is-selected" : ""}`;
    card.dataset.id = signal.id;
    card.setAttribute("aria-pressed", String(signal.id === state.selectedId));
    card.innerHTML = `
      <div class="signal-topline">
        <span class="channel-badge ${signal.channel}">${signal.channel === "call" ? "Обаждане" : "Приложение"}</span>
        <span class="detail-id">${escapeHTML(signal.id)}</span>
      </div>
      <div class="signal-title">${escapeHTML(signal.title)}</div>
      <div class="signal-location">${escapeHTML(signal.place)}</div>
      <div class="signal-meta"><span>${escapeHTML(signal.category)}</span><span>${escapeHTML(signal.received)}</span></div>
      <div class="signal-footer">
        <span class="state-badge${reviewed ? " reviewed" : ""}">${reviewed ? "Прегледан" : "За човешки преглед"}</span>
        <span aria-hidden="true">›</span>
      </div>`;
    card.addEventListener("click", () => {
      state.selectedId = signal.id;
      render();
    });
    listElement.append(card);
  });
}

function renderDetail() {
  const signal = signals.find((item) => item.id === state.selectedId);
  if (!signal) {
    detailElement.innerHTML = '<p class="empty-state">Избери сигнал за преглед.</p>';
    return;
  }

  const reviewed = state.reviewedIds.has(signal.id);
  const factsHTML = signal.facts.map((fact) => `
    <div class="fact${fact.flagged ? " flagged" : ""}">
      <span class="fact-label">${escapeHTML(fact.label)}</span>
      <span class="fact-value">${escapeHTML(fact.value)}</span>
      ${fact.note ? `<span class="fact-note">${escapeHTML(fact.note)}</span>` : ""}
    </div>`).join("");
  const promptsHTML = signal.prompts.map((prompt, index) => `
    <label class="check-item">
      <input type="checkbox" data-prompt="${index}" ${reviewed ? "disabled" : ""}>
      <span>${escapeHTML(prompt)}</span>
    </label>`).join("");

  detailElement.innerHTML = `
    <div class="detail-header">
      <div>
        <span class="channel-badge ${signal.channel}">${signal.channel === "call" ? "Обаждане" : "Приложение"}</span>
        <h2 id="detail-heading">${escapeHTML(signal.title)}</h2>
        <p class="detail-subtitle">${escapeHTML(signal.category)} <span aria-hidden="true">·</span> ${escapeHTML(signal.place)}</p>
      </div>
      <div class="detail-time"><span class="detail-id">${escapeHTML(signal.id)}</span><br>${escapeHTML(signal.received)}</div>
    </div>
    <h3 class="section-label">КРАТКО ОПИСАНИЕ</h3>
    <div class="summary-box"><p>${escapeHTML(signal.summary)}</p></div>
    <h3 class="section-label">НАЛИЧЕН КОНТЕКСТ <span class="detail-id">· САМО ДЕМО ДАННИ</span></h3>
    <div class="fact-grid">${factsHTML}</div>
    <div class="review-note"><span aria-hidden="true">ⓘ</span><p><strong>За човешки преглед.</strong> ${escapeHTML(signal.reviewNote)}</p></div>
    <h3 class="section-label">ВЪПРОСИ ЗА УТОЧНЯВАНЕ</h3>
    <div class="checklist">${promptsHTML}</div>
    <div class="action-row">
      <button class="button button-primary" type="button" data-action="review" ${reviewed ? "disabled" : ""}>${reviewed ? "Прегледът е отбелязан" : "Отбележи преглед"}</button>
      <button class="button" type="button" data-action="clarify">Покажи уточненията</button>
    </div>
    <p class="operator-warning">Действията са локални в браузъра. Нищо не се изпраща и няма автоматично решение за сигнала.</p>`;

  detailElement.querySelector('[data-action="review"]').addEventListener("click", () => {
    state.reviewedIds.add(signal.id);
    render();
    showToast("Отбелязано е само, че операторът е прегледал примерния случай.");
  });

  detailElement.querySelector('[data-action="clarify"]').addEventListener("click", () => {
    const firstPrompt = detailElement.querySelector('input[type="checkbox"]');
    if (firstPrompt) {
      firstPrompt.scrollIntoView({ block: "center", behavior: "smooth" });
      firstPrompt.focus();
    }
    showToast("Показани са примерни въпроси; не е изпратено запитване.");
  });
}

function render() {
  renderQueue();
  renderDetail();
  document.querySelectorAll(".filter-button").forEach((button) => {
    const active = button.dataset.filter === state.filter;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function showToast(message) {
  toastElement.textContent = message;
  toastElement.classList.add("is-visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toastElement.classList.remove("is-visible"), 3200);
}

document.querySelectorAll(".filter-button").forEach((button) => {
  button.addEventListener("click", () => {
    state.filter = button.dataset.filter;
    const currentIsVisible = visibleSignals().some((signal) => signal.id === state.selectedId);
    if (!currentIsVisible && visibleSignals().length) state.selectedId = visibleSignals()[0].id;
    render();
  });
});

document.querySelector("#refresh-button").addEventListener("click", () => {
  state.reviewedIds = new Set(signals.filter((signal) => signal.reviewed).map((signal) => signal.id));
  state.filter = "all";
  state.selectedId = signals[1].id;
  render();
  showToast("Примерните данни са възстановени.");
});

render();
