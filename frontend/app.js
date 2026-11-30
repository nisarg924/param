const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

let accessToken = null; // memory only; the refresh token is an HttpOnly cookie
let refreshing = null;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// ---------- API ----------

function refreshSession() {
  refreshing ??= fetch("/api/auth/refresh", { method: "POST" })
    .then(async (response) => {
      accessToken = response.ok ? (await response.json()).access_token : null;
      return response.ok;
    })
    .catch(() => false)
    .finally(() => { refreshing = null; });
  return refreshing;
}

async function request(path, { method = "GET", body, retry = true } = {}) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let response;
  try {
    response = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
  } catch {
    throw new Error("Could not reach Param. Check your connection and try again.");
  }
  if (response.status === 401 && retry && accessToken) {
    if (await refreshSession()) return request(path, { method, body, retry: false });
    showAuth();
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw new Error(
      typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ")
        : "Something went wrong. Please try again.");
  }
  return response;
}

const api = async (path, options) => (await request(path, options)).json();

function toast(text) {
  const node = $("#toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 4000);
}

async function attempt(button, action) {
  if (button) button.disabled = true;
  try {
    await action();
  } catch (error) {
    toast(error.message);
  } finally {
    if (button) button.disabled = false;
  }
}

// ---------- Authentication ----------

const MODES = {
  login: { title: "Sign in", submit: "Sign in" },
  register: { title: "Create your account", submit: "Create account" },
  verify: { title: "Verify your email", submit: "Verify" },
  otp: { title: "Enter your sign-in code", submit: "Sign in" },
  forgot: { title: "Reset your password", submit: "Send code" },
  reset: { title: "Choose a new password", submit: "Change password" },
};
let mode = "login";

function setMode(next, message = "") {
  mode = next;
  $("#auth-title").textContent = MODES[mode].title;
  $("#auth-submit").textContent = MODES[mode].submit;
  $("#password-label").textContent =
    mode === "reset" ? "New password (10+ characters)"
      : mode === "register" ? "Password (10+ characters)" : "Password";
  for (const label of $$("#auth-form label")) {
    const active = label.dataset.for.split(" ").includes(mode);
    label.hidden = !active;
    const input = $("input", label);
    input.required = active;
    if (input.name === "password") {
      const creating = mode === "register" || mode === "reset";
      input.minLength = creating ? 10 : 0;
      input.autocomplete = creating ? "new-password" : "current-password";
    }
    // Hidden fields must not block native form validation.
    input.disabled = !active;
  }
  $("#auth-form").otp.value = "";
  setAuthMessage(message);
}

function setAuthMessage(text, isError = false) {
  $("#auth-message").textContent = text;
  $("#auth-message").classList.toggle("error", isError);
}

async function submitAuth(form) {
  const email = form.email.value.trim();
  const password = form.password.value;
  const otp = form.otp.value;
  const post = (path, body) => api(`/api/auth/${path}`, { method: "POST", body });
  if (mode === "register") {
    const { message } = await post("register", {
      name: form.name.value, email, password, consent: form.consent.checked,
    });
    return setMode("verify", message);
  }
  if (mode === "forgot") {
    const { message } = await post("password/forgot", { email });
    form.password.value = "";
    return setMode("reset", message);
  }
  if (mode === "reset") {
    const { message } = await post("password/reset", { email, otp, new_password: password });
    return setMode("login", message);
  }
  const result = mode === "verify"
    ? await post("verify-email", { email, password, otp })
    : await post("login", mode === "otp" ? { email, password, otp } : { email, password });
  if (result.otp_required) return setMode("otp", "We emailed you a code.");
  accessToken = result.access_token;
  form.reset();
  showApp();
}

$("#auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#auth-submit").disabled = true;
  try {
    await submitAuth(event.target);
  } catch (error) {
    setAuthMessage(error.message, true);
  } finally {
    $("#auth-submit").disabled = false;
  }
});
$$("[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
$("#logout").addEventListener("click", (event) => attempt(event.target, async () => {
  await api("/api/auth/logout", { method: "POST" });
  showAuth();
}));

function showAuth() {
  accessToken = null;
  $("#log").replaceChildren();
  $("#app").hidden = true;
  $("#auth").hidden = false;
  setMode("login");
}

function showApp() {
  $("#auth").hidden = true;
  $("#app").hidden = false;
  showView("chat");
}

// ---------- Views ----------

const loaders = {
  chat: loadHistory, jobs: loadRecommended, saved: loadSaved,
  applications: loadApplications, profile: loadProfile,
};

function showView(name) {
  $$(".view").forEach((view) => { view.hidden = view.id !== name; });
  $$("nav button").forEach((button) => {
    if (button.dataset.view === name) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  attempt(null, loaders[name]);
}
$$("nav button").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

// ---------- Chat ----------

const WELCOME = "Hi, I'm Param, an AI job assistant. Tell me the role and place you're looking for, or ask me to update your preferences.";
let sending = false;

function renderText(node, text) {
  node.replaceChildren();
  // Text nodes only, so replies can never inject HTML. URLs become links.
  for (const part of text.split(/(https?:\/\/[^\s<>"]+)/)) {
    if (!/^https?:\/\//.test(part)) {
      node.append(part);
      continue;
    }
    const url = part.replace(/[.,;:!?)\]]+$/, "");
    node.append(el("a", { href: url, textContent: url, target: "_blank", rel: "noopener noreferrer" }));
    node.append(part.slice(url.length));
  }
}

function addBubble(role, text) {
  const node = el("div", { className: `bubble ${role}` });
  renderText(node, text);
  $("#log").append(node);
  node.scrollIntoView({ block: "end" });
  return node;
}

async function loadHistory() {
  if (sending) return;
  const messages = await api("/api/chat/history");
  $("#log").replaceChildren();
  if (!messages.length) addBubble("assistant", WELCOME);
  messages.forEach((m) => addBubble(m.role, m.content));
}

async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const events = buffer.split("\n\n");
    buffer = events.pop();
    for (const block of events) {
      const [, event, data] = block.match(/^event: (.*)\ndata: (.*)$/s);
      yield { event, data: JSON.parse(data) };
    }
  }
}

async function send(text) {
  if (sending || !text.trim()) return;
  sending = true;
  $("#confirm").hidden = true;
  $("#chat-form button").disabled = true;
  $("#log").setAttribute("aria-busy", "true");
  addBubble("user", text);
  const bubble = addBubble("assistant", "Thinking…");
  let streamed = "";
  let finished = false;
  try {
    const response = await request("/api/chat/stream", { method: "POST", body: { message: text } });
    for await (const { event, data } of readEvents(response)) {
      if (event === "token") {
        streamed += data;
        bubble.textContent = streamed;
      } else if (event === "done") {
        finished = true;
        renderText(bubble, data.reply);
        $("#confirm").hidden = !data.needs_confirmation;
      } else {
        throw new Error(data.detail);
      }
      bubble.scrollIntoView({ block: "end" });
    }
    if (!finished) throw new Error("The reply was interrupted. Please try again.");
  } catch (error) {
    bubble.classList.add("error");
    bubble.textContent = error.message;
  } finally {
    sending = false;
    $("#chat-form button").disabled = false;
    $("#log").setAttribute("aria-busy", "false");
  }
}

$("#chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (sending) return;
  const text = $("#chat-input").value;
  $("#chat-input").value = "";
  send(text);
});
$$("[data-answer]").forEach((b) => b.addEventListener("click", () => send(b.dataset.answer)));
$("#clear-chat").addEventListener("click", (event) => attempt(event.target, async () => {
  if (!confirm("Clear this conversation?")) return;
  await api("/api/chat/history", { method: "DELETE" });
  await loadHistory();
}));

// ---------- Jobs ----------

const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });

function salary({ salary_min: low, salary_max: high }) {
  if (!low && !high) return "Salary not stated";
  return [low, high].filter(Boolean).map((n) => rupees.format(n)).join(" to ") + " a year";
}

function jobCard(job, { saved = false, tracked = false } = {}) {
  const actions = el("div", { className: "row" });
  actions.append(el("a", { className: "button-link", href: job.apply_url, target: "_blank", rel: "noopener noreferrer", textContent: "Open apply page" }));
  const card = el("article", { className: "job" },
    el("h3", { textContent: job.title }),
    el("p", { textContent: `${job.organization} · ${job.location} · ${job.sector}` }),
    el("p", { textContent: `${salary(job)} · Deadline: ${job.deadline ?? "not stated"}` }),
    el("p", { className: "muted small", textContent: `Source: ${job.attribution}` }),
    actions);
  const action = (label, run) => {
    const button = el("button", { textContent: label });
    button.addEventListener("click", () => attempt(button, run));
    actions.append(button);
  };
  if (saved) {
    action("Remove", async () => {
      await api(`/api/jobs/${job.id}/saved`, { method: "DELETE" });
      await loadSaved();
    });
  } else if (!tracked) {
    action("Save", async () => toast((await api(`/api/jobs/${job.id}/saved`, { method: "PUT" })).message));
  }
  if (!tracked) {
    action("Track application", async () =>
      toast((await api(`/api/jobs/${job.id}/application`, { method: "POST" })).message));
    action("Check eligibility", async () => {
      const result = await api(`/api/jobs/${job.id}/eligibility`);
      const items = [["Met", result.met], ["Not met", result.unmet], ["Check", result.unknown]]
        .flatMap(([label, list]) => list.map((text) => el("li", { textContent: `${label}: ${text}` })));
      $(".eligibility", card)?.remove();
      card.append(el("div", { className: "eligibility" },
        el("p", { textContent: result.note, className: "muted small" }), el("ul", {}, ...items)));
    });
  }
  return card;
}

function renderJobs(container, jobs, empty, options) {
  container.replaceChildren(
    ...(jobs.length ? jobs.map((job) => jobCard(job, options)) : [el("p", { className: "muted", textContent: empty })]));
}

async function loadRecommended() {
  const jobs = await api("/api/jobs/recommended");
  renderJobs($("#jobs-list"), jobs, "No matches for your preferences yet. Try a search, or widen your profile.");
}
$("#search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  attempt($("button", form), async () => {
    const params = new URLSearchParams({ sector: form.sector.value, remote: form.remote.checked, limit: 30 });
    for (const name of ["query", "location"]) if (form[name].value.trim()) params.set(name, form[name].value.trim());
    renderJobs($("#jobs-list"), await api(`/api/jobs?${params}`), "No open jobs matched. Try fewer filters.");
  });
});

async function loadSaved() {
  renderJobs($("#saved-list"), await api("/api/jobs/saved"), "Nothing saved yet. Save jobs from the Jobs tab or ask Param.", { saved: true });
}

const STATUSES = ["draft", "applied", "interview", "offer", "rejected", "withdrawn"];
async function loadApplications() {
  const applications = await api("/api/applications");
  const cards = applications.map((application) => {
    const card = jobCard(application.job, { tracked: true });
    const select = el("select", { ariaLabel: "Application status" },
      ...STATUSES.map((s) => el("option", { value: s, textContent: s, selected: s === application.status })));
    select.addEventListener("change", () => attempt(select, async () =>
      toast((await api(`/api/applications/${application.id}`, { method: "PATCH", body: { status: select.value } })).message)));
    $(".row", card).append(select);
    return card;
  });
  $("#applications-list").replaceChildren(...(cards.length ? cards : [el("p", { className: "muted", textContent: "No applications tracked yet." })]));
}

// ---------- Profile ----------

const LISTS = ["preferred_roles", "skills"];
const NUMBERS = ["experience_years", "min_salary"];

async function loadProfile() {
  const me = await api("/api/me");
  $("#identity").textContent = `${me.name} · ${me.email}${me.phone ? ` · WhatsApp ${me.phone}` : ""}`;
  const form = $("#profile-form");
  for (const [key, value] of Object.entries(me.preferences)) {
    if (key === "remote") form.remote.checked = value;
    else form[key].value = Array.isArray(value) ? value.join(", ") : value ?? "";
  }
}
$("#profile-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const body = Object.fromEntries(new FormData(form));
  for (const key of LISTS) body[key] = body[key].split(",").map((s) => s.trim()).filter(Boolean);
  for (const key of NUMBERS) body[key] = body[key] === "" ? null : Number(body[key]);
  for (const key of ["location", "education"]) body[key] = body[key].trim() || null;
  body.remote = form.remote.checked;
  attempt($("button", form), async () => {
    await api("/api/me/preferences", { method: "PATCH", body });
    toast("Preferences saved.");
  });
});
$("#phone-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const { phone, otp } = event.target;
  const verify = event.submitter?.value === "verify";
  attempt(event.submitter, async () => {
    const result = await api(`/api/auth/phone/${verify ? "verify" : "start"}`, {
      method: "POST", body: verify ? { phone: phone.value, otp: otp.value } : { phone: phone.value },
    });
    toast(result.message);
    if (verify) await loadProfile();
  });
});
$("#delete-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!confirm("Permanently delete your account?")) return;
  const form = event.target;
  attempt($("button", form), async () => {
    await api("/api/me", { method: "DELETE", body: { password: form.password.value } });
    form.reset();
    showAuth();
  });
});

// ---------- Start ----------

if (await refreshSession()) showApp();
else showAuth();
