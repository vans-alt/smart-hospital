// CityCare Smart Hospital web console: one SPA, views chosen by the signed-in role.
const S = { token: sessionStorage.getItem("tok"), me: JSON.parse(sessionStorage.getItem("me") || "null"), chat: {} };
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pill = (v) => `<span class="pill ${esc(v)}">${esc(String(v ?? "").replace(/_/g, " "))}</span>`;
const dt = (v) => (v ? String(v).replace("T", " ").slice(0, 16) : "-");
const today = () => new Date().toISOString().slice(0, 10);

function toast(m, ms = 3500) { const t = $("#toast"); t.textContent = m; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), ms); }

async function api(method, path, body) {
  const r = await fetch("/api" + path, { method, headers: { "content-type": "application/json", ...(S.token ? { authorization: "Bearer " + S.token } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  if (r.status === 401 && S.token) { logout(); throw new Error("Session expired - please sign in again"); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data.error && `${data.error.code}: ${data.error.message}`) || r.statusText);
  return data;
}
const get = (p) => api("GET", p), post = (p, b) => api("POST", p, b || {}), put = (p, b) => api("PUT", p, b);
async function safe(fn) { try { await fn(); } catch (e) { toast(e.message, 6000); } }
function table(rows, cols) {
  if (!rows || !rows.length) return `<p class="muted">Nothing to show.</p>`;
  return `<table><tr>${cols.map((c) => `<th>${c[0]}</th>`).join("")}</tr>${rows.map((r) => `<tr>${cols.map((c) => `<td>${c[1](r)}</td>`).join("")}</tr>`).join("")}</table>`;
}
function aiBox(res) {
  if (!res) return "";
  const cites = (res.citations || []).map(esc).join(", ");
  return `<div class="card ai"><div class="tag">${esc(res.label || "AI-generated")} &middot; ${esc(res.agent || "")} ${res.autonomy ? "&middot; " + esc(res.autonomy) : ""}</div>
    <p>${esc(res.reply)}</p>${res.draft ? `<pre>${esc(res.draft)}</pre>` : ""}${cites ? `<div class="muted">Sources: ${cites}</div>` : ""}
    ${res.approval_id ? `<div class="muted">Approval ${esc(res.approval_id)} queued.</div>` : ""}</div>`;
}

// ---------------------------------------------------------------- login
async function loginView() {
  $("#nav").innerHTML = ""; $("#who").innerHTML = "";
  let users = [];
  try { users = await get("/identity/v1/auth/demo-users"); } catch (e) {}
  $("#view").innerHTML = `<div class="landing"><div>
    <div class="hero"><h1>Compassionate care,<br>powered by smart technology</h1>
      <p>Book appointments, see your lab results and bills, and talk to our AI care assistant, any time. Our clinicians review every AI suggestion.</p>
      <div class="stats"><div><b>320</b><span>beds across 5 wards</span></div><div><b>7</b><span>specialty departments</span></div><div><b>24x7</b><span>emergency and pharmacy</span></div><div><b>&lt; 10 min</b><span>critical result escalation</span></div></div></div>
    <div class="services">${[["General Medicine", "Fever, diabetes, BP"], ["Cardiology", "Heart and ECG clinic"], ["Dermatology", "Skin, hair and nails"], ["Orthopaedics", "Bones and joints"],
      ["Paediatrics", "Child health"], ["Diagnostics Lab", "NABL-style lab, same-day reports"], ["Pharmacy", "AI-checked prescriptions"], ["Insurance Desk", "Cashless claim pre-check"]]
      .map(([a, b]) => `<div><b>${a}</b><span>${b}</span></div>`).join("")}</div></div>
    <div><div class="card login"><h2>Sign in to CityCare</h2><p class="muted">Patients, staff and partners use one secure sign-in.</p>
      <label>Username</label><input id="u" autocomplete="username"><label>Password</label><input id="p" type="password" value="Passw0rd!" autocomplete="current-password">
      <p><button id="go" style="width:100%">Sign in</button></p>
      <h3>Demo accounts (synthetic)</h3><div class="users">${users.map((u) =>
      `<button data-u="${esc(u.username)}">${esc(u.username)}<small>${esc(u.role.replace("_", " "))}</small></button>`).join("")}</div></div>
      <div class="emgcard"><b>Medical emergency?</b> Call <b>108</b> or come straight to the Emergency department. Do not use online chat for emergencies.</div></div></div>`;
  const go = () => safe(async () => {
    const r = await post("/identity/v1/auth/login", { username: $("#u").value, password: $("#p").value });
    S.token = r.access_token; S.me = r; sessionStorage.setItem("tok", r.access_token); sessionStorage.setItem("me", JSON.stringify(r)); boot();
  });
  $("#go").onclick = go; $("#p").onkeydown = (e) => e.key === "Enter" && go();
  document.querySelectorAll(".users button").forEach((b) => (b.onclick = () => { $("#u").value = b.dataset.u; go(); }));
}
function logout() { S.token = null; S.me = null; sessionStorage.clear(); loginView(); }

// ---------------------------------------------------------------- shared views
function chatView(title, agentHint, intro) {
  return async () => {
    const key = agentHint || "chat";
    S.chat[key] = S.chat[key] || { sid: null, msgs: [{ a: intro }] };
    const st = S.chat[key];
    $("#view").innerHTML = `<h2>${title}</h2><div class="chat" id="chat"></div>
      <div class="row" style="margin-top:8px"><input id="msg" placeholder="Type a message, e.g. 'I need a skin doctor tomorrow morning'"><button id="send" style="flex:0">Send</button></div>
      <p class="muted">Bookings happen only after you confirm. For emergencies call 108.</p>`;
    const draw = () => { $("#chat").innerHTML = st.msgs.map((m) => m.u ? `<div class="msg u">${esc(m.u)}</div>` :
      `<div class="msg a ${m.esc ? "esc" : ""}">${esc(m.a)}${m.cites ? `<div class="muted">Sources: ${esc(m.cites)}</div>` : ""}</div>`).join(""); $("#chat").scrollTop = 1e6; };
    draw();
    const send = () => safe(async () => {
      const text = $("#msg").value.trim(); if (!text) return; $("#msg").value = ""; st.msgs.push({ u: text }); draw();
      const r = await post("/agents/v1/chat", { message: text, session_id: st.sid, context: S.ctxPatient ? { patient_id: S.ctxPatient } : {} });
      st.sid = r.session_id; st.msgs.push({ a: r.reply, esc: r.escalated, cites: (r.citations || []).join(", ") }); draw();
    });
    $("#send").onclick = send; $("#msg").onkeydown = (e) => e.key === "Enter" && send();
  };
}

async function approvalsView() {
  const rows = await get("/agents/v1/approvals");
  $("#view").innerHTML = `<h2>AI approvals queue</h2><p class="muted">AI drafts never take effect until you approve. You may edit the text first.</p>` +
    (rows.length ? rows.map((a) => `<div class="card ai"><div class="tag">${esc(a.label)} &middot; ${esc(a.agent)} &middot; ${esc(a.kind)}</div>
      <b>${esc(a.title)}</b> <span class="muted">${dt(a.created_at)} &middot; patient ${esc(a.patient_id || "-")}</span>
      ${a.payload.text !== undefined ? `<textarea id="t-${a.id}" style="min-height:160px">${esc(a.payload.text)}</textarea>` : `<pre>${esc(JSON.stringify(a.payload, null, 2))}</pre>`}
      <div class="row" style="margin-top:8px"><input id="r-${a.id}" placeholder="Reason (required to reject)">
      <button class="ok" data-ok="${a.id}" style="flex:0">Approve</button><button class="bad" data-no="${a.id}" style="flex:0">Reject</button></div></div>`).join("")
      : `<p class="muted">No approvals waiting.</p>`);
  const decide = (id, decision) => safe(async () => {
    const t = document.getElementById("t-" + id), reason = document.getElementById("r-" + id).value;
    if (decision === "reject" && !reason) throw new Error("Give a reason to reject");
    await post(`/agents/v1/approvals/${id}/decide`, { decision, text: t ? t.value : null, reason }); toast(`Approval ${decision}d`); approvalsView();
  });
  document.querySelectorAll("[data-ok]").forEach((b) => (b.onclick = () => decide(b.dataset.ok, "approve")));
  document.querySelectorAll("[data-no]").forEach((b) => (b.onclick = () => decide(b.dataset.no, "reject")));
}

// ---------------------------------------------------------------- patient
async function patientHome() {
  const pid = S.me.patient_id;
  const [appts, results, bills] = await Promise.all([get("/appointment/v1/appointments?status=booked,checked_in,completed"),
    get(`/lab/v1/lab/patients/${pid}/results`), get("/billing/v1/invoices")]);
  $("#view").innerHTML = `<h2>My health portal</h2><h3>Appointments</h3>${table(appts, [["When", (a) => dt(a.slot_start)], ["Department", (a) => esc(a.department.replace("_", " "))],
    ["Status", (a) => pill(a.status)], ["", (a) => a.status === "booked" ? `<button class="sec" data-c="${a.id}">Cancel</button>` : ""]])}
    <h3>Lab results</h3>${results.map((o) => `<div class="card"><b>${esc(o.id)}</b> ${dt(o.resulted_at)}
      ${o.explanation ? `<div class="ai card" style="margin-top:8px"><div class="tag">Explanation released by your doctor</div>${esc(o.explanation)}</div>` : `<p class="muted">${esc(o.status)}</p>`}</div>`).join("") || `<p class="muted">No results yet.</p>`}
    <h3>Bills</h3>${table(bills, [["Invoice", (i) => esc(i.id)], ["Total (INR)", (i) => i.total.toFixed(2)], ["Status", (i) => pill(i.status)],
      ["", (i) => `<button class="sec" data-x="${i.id}">Explain my bill</button> <a href="#" data-pdf="${i.id}">PDF</a>`]])}<div id="bx"></div>`;
  document.querySelectorAll("[data-c]").forEach((b) => (b.onclick = () => safe(async () => { if (confirm("Cancel this appointment?")) { await post(`/appointment/v1/appointments/${b.dataset.c}/cancel`); patientHome(); } })));
  document.querySelectorAll("[data-x]").forEach((b) => (b.onclick = () => safe(async () => {
    $("#bx").innerHTML = aiBox(await post("/agents/v1/agents/billing_insurance/run", { invoice_id: b.dataset.x, intent: "explain" })); })));
  document.querySelectorAll("[data-pdf]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); openPdf(a.dataset.pdf); }));
}
async function openPdf(id) { const r = await fetch(`/api/billing/v1/invoices/${id}/pdf`, { headers: { authorization: "Bearer " + S.token } }); window.open(URL.createObjectURL(await r.blob())); }
async function profileView() {
  const p = await get(`/patient/v1/patients/${S.me.patient_id}`);
  $("#view").innerHTML = `<h2>My details</h2><div class="card"><p><b>${esc(p.first_name)} ${esc(p.last_name)}</b> &middot; ${esc(p.id)} &middot; born ${esc(p.dob)}</p>
    <div class="row"><div><label>Phone</label><input id="ph" value="${esc(p.phone)}"></div><div><label>E-mail</label><input id="em" value="${esc(p.email || "")}"></div>
    <div><label>Reminder channel</label><select id="ch"><option ${p.preferred_channel === "sms" ? "selected" : ""}>sms</option><option ${p.preferred_channel === "email" ? "selected" : ""}>email</option></select></div></div>
    <p><button id="sv">Save</button></p><p class="muted">Every change is audited.</p></div>`;
  $("#sv").onclick = () => safe(async () => { await put(`/patient/v1/patients/${p.id}`, { phone: $("#ph").value, email: $("#em").value || null, preferred_channel: $("#ch").value }); toast("Saved"); });
}

// ---------------------------------------------------------------- reception
async function receptionView() {
  const appts = await get(`/appointment/v1/appointments?date=${today()}`);
  $("#view").innerHTML = `<h2>Reception - today</h2>${table(appts, [["Time", (a) => esc(a.slot_start.slice(11))], ["Patient", (a) => esc(a.patient_id)],
    ["Department", (a) => esc(a.department.replace("_", " "))], ["Status", (a) => pill(a.status)],
    ["", (a) => a.status === "booked" ? `<button data-ci="${a.id}">Check in</button> <button class="sec" data-ns="${a.id}">No-show</button>` : ""]])}
    <h3>Book for a patient</h3><div class="card"><div class="row"><div><label>Patient id</label><input id="bp" placeholder="P-1003"></div>
    <div><label>Department</label><select id="bd"></select></div><div><label>Date</label><input id="bdt" type="date" value="${today()}"></div></div>
    <p><button id="bs">Find slots</button></p><div id="bsl"></div></div>`;
  const deps = await get("/doctor-staff/v1/departments");
  if (!$("#bd")) return;  // user navigated away while loading
  deps.forEach((d) => $("#bd").insertAdjacentHTML("beforeend", `<option value="${d.id}">${esc(d.name)}</option>`));
  document.querySelectorAll("[data-ci]").forEach((b) => (b.onclick = () => safe(async () => { await post(`/appointment/v1/appointments/${b.dataset.ci}/checkin`); toast("Checked in - encounter opened"); receptionView(); })));
  document.querySelectorAll("[data-ns]").forEach((b) => (b.onclick = () => safe(async () => { await post(`/appointment/v1/appointments/${b.dataset.ns}/noshow`); receptionView(); })));
  $("#bs").onclick = () => safe(async () => {
    const sl = await get(`/appointment/v1/appointments/search-slots?department=${$("#bd").value}&date=${$("#bdt").value}`);
    $("#bsl").innerHTML = table(sl.slice(0, 12), [["Time", (s) => dt(s.start)], ["Doctor", (s) => esc(s.doctor_name)], ["", (s) => `<button data-bk="${s.id}">Book</button>`]]);
    document.querySelectorAll("[data-bk]").forEach((b) => (b.onclick = () => safe(async () => {
      const a = await post("/appointment/v1/appointments", { patient_id: $("#bp").value.trim(), slot_id: b.dataset.bk, channel: "reception" }); toast(`Booked ${a.id}`); receptionView(); })));
  });
}
async function registerView() {
  $("#view").innerHTML = `<h2>Register patient</h2><div class="card"><div class="row"><div><label>First name</label><input id="fn"></div><div><label>Last name</label><input id="ln"></div>
    <div><label>Date of birth</label><input id="dob" type="date"></div><div><label>Gender</label><select id="g"><option>female</option><option>male</option><option>other</option><option>unspecified</option></select></div></div>
    <div class="row"><div><label>Phone</label><input id="ph" placeholder="+9198XXXXXXXX"></div><div><label>E-mail</label><input id="em"></div>
    <div><label>Insurer</label><select id="ins"><option value="">none</option><option>Star Health</option><option>Care Insure</option><option>Govt Scheme</option></select></div><div><label>Policy id</label><input id="iid"></div></div>
    <label><input type="checkbox" id="cons" style="width:auto"> Patient consents to data processing for care (required)</label><p><button id="reg">Register</button></p></div>
    <h3>Search</h3><div class="row"><input id="q" placeholder="Name, id or phone"><button id="sq" style="flex:0">Search</button></div><div id="sr"></div>`;
  $("#reg").onclick = () => safe(async () => {
    const p = await post("/patient/v1/patients", { first_name: $("#fn").value, last_name: $("#ln").value, dob: $("#dob").value, gender: $("#g").value, phone: $("#ph").value,
      email: $("#em").value || null, insurance_provider: $("#ins").value || null, insurance_id: $("#iid").value || null, consent_given: $("#cons").checked });
    toast(`Registered ${p.id}`);
  });
  $("#sq").onclick = () => safe(async () => { const r = await get(`/patient/v1/patients?q=${encodeURIComponent($("#q").value)}`);
    $("#sr").innerHTML = table(r.items, [["Id", (p) => esc(p.id)], ["Name", (p) => esc(p.first_name + " " + p.last_name)], ["DOB", (p) => esc(p.dob)], ["Phone", (p) => esc(p.phone)]]); });
}

// ---------------------------------------------------------------- nurse
async function triageView() {
  $("#view").innerHTML = `<h2>Triage assistant</h2><div class="card"><div class="row"><div><label>Patient id</label><input id="tp" placeholder="P-1003"></div><div><label>Encounter id (optional)</label><input id="te"></div><div><label>Age</label><input id="ta" type="number"></div></div>
    <label>Symptoms (free text)</label><textarea id="ts" placeholder="e.g. fever and cough for two days"></textarea>
    <div class="row"><div><label>Temp C</label><input id="vt" type="number" step="0.1"></div><div><label>Pulse</label><input id="vp" type="number"></div><div><label>SpO2</label><input id="vs" type="number"></div><div><label>BP systolic</label><input id="vb" type="number"></div></div>
    <p><button id="tg">Get triage suggestion</button> <button class="sec" id="sv">Save vitals to encounter</button></p></div><div id="tr"></div>`;
  const vit = () => Object.fromEntries([["temperature_c", "#vt"], ["pulse_bpm", "#vp"], ["spo2", "#vs"], ["bp_systolic", "#vb"]].filter(([, s]) => $(s).value).map(([k, s]) => [k, Number($(s).value)]));
  $("#tg").onclick = () => safe(async () => {
    const r = await post("/agents/v1/agents/triage/run", { patient_id: $("#tp").value || null, encounter_id: $("#te").value || null, age: $("#ta").value ? Number($("#ta").value) : null, symptoms: $("#ts").value, vitals: vit() });
    const d = r.data || {};
    $("#tr").innerHTML = (r.escalated || d.red_flag ? `<div class="allergy">EMERGENCY ESCALATION - nurse station alerted. ${esc((r.red_flags || []).join(", "))}</div>` : "") + aiBox(r) +
      (d.urgency ? `<div class="card">Urgency ${pill(d.urgency)} Department ${pill(d.department)}<ul>${(d.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul><p class="muted">${esc(d.disclaimer || "")}</p></div>` : "");
  });
  $("#sv").onclick = () => safe(async () => { await put(`/emr/v1/encounters/${$("#te").value}/vitals`, vit()); toast("Vitals saved"); });
}
async function bedsView() {
  const [occ, adms] = await Promise.all([get("/bed-ward/v1/occupancy"), get("/bed-ward/v1/admissions")]);
  const canAdmit = ["nurse", "doctor"].includes(S.me.role);
  $("#view").innerHTML = `<h2>Beds and wards</h2><div class="grid">${occ.wards.map((w) => `<div class="kpi"><small>${esc(w.ward)}</small><b>${Math.round(w.occupancy_ratio * 100)}%</b><small>${w.occupied}/${w.beds} occupied &middot; INR ${w.rate_per_day}/day</small></div>`).join("")}</div>
    ${canAdmit ? `<h3>Admit</h3><div class="card row"><div><label>Patient id</label><input id="ap"></div><div><label>Ward</label><select id="aw">${occ.wards.map((w) => `<option value="${w.ward_id}">${esc(w.ward)}</option>`).join("")}</select></div><div><label>Reason</label><input id="ar"></div><div><label>&nbsp;</label><button id="ad">Admit</button></div></div>` : ""}
    <h3>Current admissions</h3>${table(adms, [["Admission", (a) => esc(a.id)], ["Patient", (a) => esc(a.patient_id)], ["Bed", (a) => esc(a.bed_id)], ["Since", (a) => dt(a.admitted_at)],
      ["", (a) => canAdmit ? `<button class="sec" data-dc="${a.id}">Discharge</button>` : ""]])}`;
  if (canAdmit) $("#ad").onclick = () => safe(async () => { const a = await post("/bed-ward/v1/admissions", { patient_id: $("#ap").value, ward_id: $("#aw").value, reason: $("#ar").value }); toast(`Admitted to ${a.bed_id}`); bedsView(); });
  document.querySelectorAll("[data-dc]").forEach((b) => (b.onclick = () => safe(async () => { if (confirm("Discharge? The bed is released and the invoice generated.")) { await post(`/bed-ward/v1/admissions/${b.dataset.dc}/discharge`); bedsView(); } })));
}

// ---------------------------------------------------------------- doctor
async function doctorQueue() {
  const [appts, alerts] = await Promise.all([get(`/appointment/v1/appointments?doctor_id=${S.me.doctor_id || ""}&status=checked_in,in_consultation`),
    get(`/lab/v1/lab/critical-alerts?status=raised,sent`)]);
  $("#view").innerHTML = `<h2>My clinic</h2>${alerts.length ? `<h3>Critical lab alerts</h3>${table(alerts, [["Raised", (a) => dt(a.created_at)], ["Patient", (a) => esc(a.patient_id)], ["Test", (a) => `${esc(a.test_name)} ${pill("critical_high")}`],
    ["Status", (a) => pill(a.status)], ["", (a) => `<button class="bad" data-ack="${a.id}">Acknowledge</button>`]])}` : ""}
    <h3>Waiting patients</h3>${table(appts, [["Slot", (a) => dt(a.slot_start)], ["Patient", (a) => esc(a.patient_id)], ["Status", (a) => pill(a.status)], ["", (a) => `<button data-op="${a.id}|${a.patient_id}|${a.status}">Open</button>`]])}
    <h3>Open an encounter by patient</h3><div class="row"><input id="pp" placeholder="P-1001"><button id="po" style="flex:0">Open records</button></div>`;
  document.querySelectorAll("[data-ack]").forEach((b) => (b.onclick = () => safe(async () => { await post(`/lab/v1/lab/critical-alerts/${b.dataset.ack}/ack`); toast("Acknowledged"); doctorQueue(); })));
  document.querySelectorAll("[data-op]").forEach((b) => (b.onclick = () => safe(async () => {
    const [aid, pid, st] = b.dataset.op.split("|"); if (st === "checked_in") await post(`/appointment/v1/appointments/${aid}/start`); patientChart(pid); })));
  $("#po").onclick = () => safe(() => patientChart($("#pp").value.trim()));
}
async function patientChart(pid) {
  const h = await get(`/emr/v1/patients/${pid}/history`);
  let enc = h.encounters.find((e) => e.status === "open");
  if (!enc) enc = await post("/emr/v1/encounters", { patient_id: pid, department: null });
  const stock = await get("/pharmacy/v1/stock");
  $("#view").innerHTML = `<h2>Patient ${esc(pid)} &middot; encounter ${esc(enc.id)} ${pill(enc.status)}</h2>
    ${h.allergies.length ? `<div class="allergy">ALLERGIES: ${h.allergies.map((a) => `${esc(a.substance)} (${esc(a.severity)})`).join(", ")}</div>` : `<p class="muted">No allergies recorded.</p>`}
    <div class="card"><b>Vitals</b> <span class="muted">${esc(JSON.stringify(enc.vitals || {}))}</span>${(enc.triage || []).map((t) => `<div class="muted">Triage (${esc(t.source)}): ${pill(t.urgency)} ${esc(t.department)}</div>`).join("")}
    <label>Complaints</label><textarea id="cc">${esc(enc.complaints || "")}</textarea><label>Assessment (clinician)</label><textarea id="dx">${esc(enc.diagnosis || "")}</textarea>
    <label>Plan</label><textarea id="pl">${esc(enc.plan || "")}</textarea><p><button id="sv">Save notes (keeps history)</button></p></div>
    <div class="card"><b>Order lab tests</b><div class="row"><input id="lt" value="CBC, GLU"><button id="lo" style="flex:0">Order</button></div>${table(enc.lab_orders, [["Order", (o) => esc(o.id)], ["Tests", (o) => esc(o.tests.join(", "))], ["Status", (o) => pill(o.status)], ["", (o) => o.abnormal ? pill("abnormal") : ""]])}</div>
    <div class="card"><b>Prescribe</b><div class="row"><select id="rd">${stock.map((d) => `<option value="${d.id}|${esc(d.name)}|${d.strength_mg}">${esc(d.name)}</option>`).join("")}</select><input id="rf" type="number" value="2" title="times/day"><input id="rdays" type="number" value="5" title="days"><button id="ra" class="sec" style="flex:0">Add</button></div>
      <div id="rl" class="muted"></div><p><button id="rx">Issue prescription</button></p>${table(enc.prescriptions, [["Rx", (p) => esc(p.id)], ["Items", (p) => esc(p.items.map((i) => i.name).join(", "))], ["Status", (p) => pill(p.status)]])}</div>
    <div class="card"><button id="sd" class="sec">AI draft: encounter summary</button> <button id="dd" class="sec">AI draft: discharge summary</button> <button id="cl" class="bad">Close encounter</button><div id="ai"></div>
    ${enc.summary_final ? `<h3>Approved summary</h3><pre>${esc(enc.summary_final)}</pre>` : ""}</div>`;
  const items = [];
  $("#sv").onclick = () => safe(async () => { await put(`/emr/v1/encounters/${enc.id}`, { complaints: $("#cc").value, diagnosis: $("#dx").value, plan: $("#pl").value }); toast("Saved"); });
  $("#lo").onclick = () => safe(async () => { await post(`/emr/v1/encounters/${enc.id}/orders`, { tests: $("#lt").value.split(",").map((x) => x.trim()).filter(Boolean) }); patientChart(pid); });
  $("#ra").onclick = () => { const [id, name, mg] = $("#rd").value.split("|"); items.push({ drug_id: id, name, dose: mg + " mg", dose_mg: Number(mg), frequency_per_day: Number($("#rf").value), days: Number($("#rdays").value) });
    $("#rl").textContent = items.map((i) => `${i.name} x${i.frequency_per_day}/day ${i.days}d`).join("; "); };
  $("#rx").onclick = () => safe(async () => { if (!items.length) throw new Error("Add at least one drug"); await post("/emr/v1/prescriptions", { encounter_id: enc.id, items }); toast("Issued - Pharmacy Safety Agent is checking it"); patientChart(pid); });
  const draft = (kind) => safe(async () => { $("#ai").innerHTML = "<p class='muted'>Drafting...</p>"; $("#ai").innerHTML = aiBox(await post("/agents/v1/agents/clinical_docs/run", { encounter_id: enc.id, kind })) + `<p class="muted">Edit and approve it in the Approvals page.</p>`; });
  $("#sd").onclick = () => draft("encounter"); $("#dd").onclick = () => draft("discharge");
  $("#cl").onclick = () => safe(async () => { await post(`/emr/v1/encounters/${enc.id}/close`, { services: ["consultation"] }); toast("Encounter closed - charges sent to billing"); doctorQueue(); });
}

// ---------------------------------------------------------------- lab
async function labView() {
  const orders = await get("/lab/v1/lab/orders?status=ordered,collected"), refs = await get("/lab/v1/lab/reference-ranges");
  const rr = Object.fromEntries(refs.filter((r) => r.name).map((r) => [r.code, r]));
  $("#view").innerHTML = `<h2>Lab worklist</h2>` + (orders.map((o) => `<div class="card"><b>${esc(o.id)}</b> patient ${esc(o.patient_id)} &middot; ordered ${dt(o.ordered_at)} ${pill(o.status)}
    <div class="row">${o.tests.map((t) => `<div><label>${esc(rr[t]?.name || t)} (${esc(rr[t]?.unit || "")}; ${rr[t]?.low}-${rr[t]?.high})</label><input data-o="${o.id}" data-t="${t}" type="number" step="any"></div>`).join("")}</div>
    <p><button class="sec" data-col="${o.id}">Sample collected</button> <button data-res="${o.id}">Submit results</button></p></div>`).join("") || `<p class="muted">No pending orders.</p>`);
  document.querySelectorAll("[data-col]").forEach((b) => (b.onclick = () => safe(async () => { await post(`/lab/v1/lab/orders/${b.dataset.col}/collect`); labView(); })));
  document.querySelectorAll("[data-res]").forEach((b) => (b.onclick = () => safe(async () => {
    const results = [...document.querySelectorAll(`[data-o="${b.dataset.res}"]`)].filter((i) => i.value !== "").map((i) => ({ test: i.dataset.t, value: Number(i.value) }));
    const r = await post(`/lab/v1/lab/orders/${b.dataset.res}/results`, { results });
    toast(r.critical_alerts ? `${r.critical_alerts} CRITICAL value(s): doctor alerted` : r.abnormal ? "Abnormal values flagged" : "Results saved"); labView(); })));
}

// ---------------------------------------------------------------- pharmacy
async function pharmacyView() {
  const q = await get("/pharmacy/v1/pharmacy/queue");
  $("#view").innerHTML = `<h2>Pharmacy queue</h2>` + (q.map((r) => `<div class="card"><b>${esc(r.id)}</b> patient ${esc(r.patient_id)} ${pill(r.status)} <span class="muted">${dt(r.received_at)}</span>
    <ul>${r.items.map((i) => `<li>${esc(i.name)} ${esc(i.dose)} x${i.frequency_per_day}/day, ${i.days} days (qty ${i.qty})</li>`).join("")}</ul>
    ${r.warnings.length ? `<div class="card ai"><div class="tag">AI safety warnings (Pharmacy Safety Agent, L1)</div>${r.warnings.map((w) => `<div>${pill(w.severity)} ${esc(w.message)} <span class="muted">[${esc(w.source)}]</span></div>`).join("")}</div>`
      : `<p class="muted">No warnings recorded yet. <button class="sec" data-chk="${r.id}">Run safety check</button></p>`}
    ${r.status === "pending_review" ? `<div class="row"><input id="why-${r.id}" placeholder="Reason (required for override/reject or high warnings)"><button class="ok" data-d="${r.id}|approve" style="flex:0">Approve</button><button class="sec" data-d="${r.id}|override" style="flex:0">Override</button><button class="bad" data-d="${r.id}|reject" style="flex:0">Reject</button></div>`
      : r.status === "verified" ? `<button data-disp="${r.id}">Dispense</button>` : ""}</div>`).join("") || `<p class="muted">Queue is empty.</p>`);
  document.querySelectorAll("[data-chk]").forEach((b) => (b.onclick = () => safe(async () => { await post("/agents/v1/agents/pharmacy_safety/run", { prescription_id: b.dataset.chk }); pharmacyView(); })));
  document.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => safe(async () => { const [id, d] = b.dataset.d.split("|");
    await post(`/pharmacy/v1/pharmacy/prescriptions/${id}/review`, { decision: d, reason: document.getElementById("why-" + id).value || null }); pharmacyView(); })));
  document.querySelectorAll("[data-disp]").forEach((b) => (b.onclick = () => safe(async () => { await post("/pharmacy/v1/dispense", { prescription_id: b.dataset.disp }); toast("Dispensed"); pharmacyView(); })));
}
async function stockView() {
  const s = await get("/pharmacy/v1/stock");
  $("#view").innerHTML = `<h2>Stock</h2>${table(s, [["Drug", (d) => esc(d.name)], ["Category", (d) => esc(d.category)], ["Stock", (d) => d.stock], ["Reorder at", (d) => d.reorder_level],
    ["", (d) => (d.low ? pill("low") : "") + (S.me.role === "pharmacist" ? ` <button class="sec" data-rs="${d.id}">+100</button>` : "")]])}`;
  document.querySelectorAll("[data-rs]").forEach((b) => (b.onclick = () => safe(async () => { await post(`/pharmacy/v1/stock/${b.dataset.rs}/restock`, { qty: 100 }); stockView(); })));
}

// ---------------------------------------------------------------- billing
async function billingView() {
  const inv = await get("/billing/v1/invoices");
  $("#view").innerHTML = `<h2>Billing</h2><div class="card row"><div><label>Patient id</label><input id="bp"></div><div><label>Type</label><select id="bk"><option>opd</option><option>ipd</option></select></div><div><label>&nbsp;</label><button id="bg">Generate invoice from charges</button></div></div>
    ${table(inv, [["Invoice", (i) => esc(i.id)], ["Patient", (i) => esc(i.patient_id)], ["Type", (i) => esc(i.kind)], ["Total", (i) => i.total.toFixed(2)], ["Paid", (i) => i.paid.toFixed(2)], ["Status", (i) => pill(i.status)],
      ["", (i) => `<button class="sec" data-open="${i.id}">Open</button>`]])}<div id="det"></div>`;
  $("#bg").onclick = () => safe(async () => { const i = await post("/billing/v1/invoices", { patient_id: $("#bp").value, kind: $("#bk").value }); toast(`Invoice ${i.id}: INR ${i.total}`); billingView(); });
  document.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => safe(() => invoiceDetail(b.dataset.open))));
}
async function invoiceDetail(id) {
  const i = await get(`/billing/v1/invoices/${id}`);
  $("#det").innerHTML = `<div class="card"><h3>${esc(i.id)} &middot; ${pill(i.status)} &middot; INR ${i.total.toFixed(2)} ${i.reconciled ? pill("ok") : pill("failed")}</h3>
    ${table(i.items, [["Item", (c) => esc(c.description)], ["Qty", (c) => c.qty], ["Unit", (c) => c.unit_price.toFixed(2)], ["Amount", (c) => c.amount.toFixed(2)]])}
    <div class="row" style="margin-top:8px"><div><label>Insurer</label><select id="ci"><option value="">(from patient record)</option><option>Star Health</option><option>Care Insure</option><option>Govt Scheme</option></select></div>
    <div><label>Documents provided (comma separated)</label><input id="cd" value="claim_form, id_proof"></div><div><label>ICD-10 codes</label><input id="cc" placeholder="J18.9"></div></div>
    <p><button id="pc">AI claim pre-check</button> <button class="sec" id="ex">AI bill explanation</button> <button class="sec" id="pdf">PDF</button></p>
    <div class="row"><input id="pa" type="number" placeholder="Amount"><select id="pm"><option>cash</option><option>card</option><option>upi</option><option>insurance</option></select><button id="pay" style="flex:0">Record payment</button></div><div id="aio"></div></div>`;
  const list = (v) => v.split(",").map((x) => x.trim()).filter(Boolean);
  $("#pc").onclick = () => safe(async () => { const r = await post("/agents/v1/agents/billing_insurance/run", { invoice_id: id, intent: "precheck", insurer: $("#ci").value || null, documents: list($("#cd").value), diagnosis_codes: list($("#cc").value) });
    const f = (r.data?.precheck?.findings) || []; $("#aio").innerHTML = aiBox(r) + table(f, [["Type", (x) => pill(x.type)], ["Finding", (x) => esc(x.item)], ["Rule", (x) => esc(x.rule)]]); });
  $("#ex").onclick = () => safe(async () => { $("#aio").innerHTML = aiBox(await post("/agents/v1/agents/billing_insurance/run", { invoice_id: id, intent: "explain" })); });
  $("#pdf").onclick = () => openPdf(id);
  $("#pay").onclick = () => safe(async () => { await post("/billing/v1/payments", { invoice_id: id, amount: Number($("#pa").value), method: $("#pm").value }); toast("Payment recorded"); invoiceDetail(id); });
}

// ---------------------------------------------------------------- admin / sre
async function opsView() {
  $("#view").innerHTML = `<h2>Operations</h2><p><button id="br">Generate operations brief (AI)</button></p><div id="bo"></div><div id="oc"></div>`;
  const occ = await get("/bed-ward/v1/occupancy");
  $("#oc").innerHTML = `<h3>Occupancy ${Math.round(occ.occupancy_ratio * 100)}%</h3><div class="grid">${occ.wards.map((w) => `<div class="kpi"><small>${esc(w.ward)}</small><b>${Math.round(w.occupancy_ratio * 100)}%</b><small>${w.occupied}/${w.beds}</small></div>`).join("")}</div>`;
  $("#br").onclick = () => safe(async () => { $("#bo").innerHTML = "<p class='muted'>Querying metrics and services in parallel...</p>";
    const r = await post("/agents/v1/chains/operations-brief"); const d = r.data || {};
    $("#bo").innerHTML = aiBox(r) + (d.warnings?.length ? `<div class="card"><b>${d.surge ? "SURGE WARNING" : "Warnings"}</b><ul>${d.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>` : "") +
      table(d.figures || [], [["Figure", (f) => esc(f.label)], ["Value", (f) => esc(f.value)], ["Source", (f) => `<span class="muted">${esc(f.source)}</span>`]]); });
}
async function platformView() {
  const [h, alerts] = await Promise.all([get("/platform/health"), get("/notification/v1/alerts").catch(() => [])]);
  $("#view").innerHTML = `<h2>Platform health</h2>${h.grafana_url ? `<p><a href="${esc(h.grafana_url)}" target="_blank">Open Grafana dashboards</a></p>` : ""}
    <div class="grid">${Object.entries(h.services).map(([k, v]) => `<div class="kpi"><small>${esc(k)}</small><b>${pill(v === "ready" ? "ready" : "failed")}</b><small>${esc(v)}</small></div>`).join("")}</div>
    <h3>Alerts received (Alertmanager)</h3>${table(alerts, [["When", (a) => dt(a.received_at)], ["Alert", (a) => esc(a.name)], ["Severity", (a) => esc(a.severity)], ["Status", (a) => pill(a.status === "firing" ? "failed" : "ok")], ["Summary", (a) => esc(a.summary)]])}
    <h3>Failed work (dead letters, failed notifications, expired approvals)</h3><div id="fw"><p class="muted">Loading...</p></div>
    <p class="muted">SRE access contains no patient content.</p>`;
  const svcs = ["notification", "lab", "emr", "billing", "pharmacy", "appointment", "agents"];
  const rows = (await Promise.all(svcs.map((s) => get(`/${s}/v1/failed-work`).then((r) => r.map((x) => ({ ...x, svc: s }))).catch(() => [])))).flat();
  $("#fw").innerHTML = table(rows, [["Service", (f) => esc(f.svc)], ["Kind", (f) => pill(f.kind)], ["Reference", (f) => esc(f.reference)], ["Error", (f) => esc(f.error_code)],
    ["Since", (f) => dt(f.created_at)], ["", (f) => `<button class="sec" data-rd="${f.svc}|${f.id}">Re-drive</button>`]]);
  document.querySelectorAll("[data-rd]").forEach((b) => (b.onclick = () => safe(async () => { const [s, id] = b.dataset.rd.split("|");
    await post(`/${s}/v1/failed-work/${id}/redrive`); toast("Re-driven"); platformView(); })));
}
async function notificationsView() {
  const n = await get("/notification/v1/notifications");
  $("#view").innerHTML = `<h2>Notifications</h2>${table(n, [["When", (x) => dt(x.sent_at || x.send_at)], ["Channel", (x) => esc(x.channel)], ["Message", (x) => esc(x.text)], ["Status", (x) => pill(x.status)]])}`;
}

// ---------------------------------------------------------------- routing
const MENUS = {
  patient: [["Assistant", chatView("Hospital assistant", "patient", "Hello! I can book, reschedule or cancel appointments and answer questions about CityCare. What do you need?")],
    ["My records", patientHome], ["My details", profileView], ["Messages", notificationsView]],
  receptionist: [["Today", receptionView], ["Register / search", registerView], ["Booking assistant", chatView("Booking assistant", "rec", "Set the patient id below the chat first: type e.g. 'book cardiology tomorrow for P-1003'.")], ["Beds", bedsView]],
  nurse: [["Triage", triageView], ["Beds and admissions", bedsView]],
  doctor: [["My clinic", doctorQueue], ["Approvals", approvalsView], ["Beds", bedsView], ["Messages", notificationsView]],
  lab_technician: [["Worklist", labView]],
  pharmacist: [["Queue", pharmacyView], ["Stock", stockView]],
  billing_officer: [["Invoices", billingView], ["Approvals", approvalsView]],
  administrator: [["Operations", opsView], ["Beds", bedsView], ["Stock", stockView], ["Platform", platformView], ["Approvals", approvalsView]],
  sre: [["Platform", platformView]],
};
function boot() {
  if (!S.token) return loginView();
  $("#who").innerHTML = `<span class="avatar">${esc((S.me.display_name || "?").replace(/^(Dr\.?|Mr\.?|Ms\.?)\s*/, "").slice(0, 1))}</span><span><b>${esc(S.me.display_name)}</b><span class="role">${esc(S.me.role.replace("_", " "))}</span></span> <button class="sec" id="lo">Sign out</button>`;
  $("#lo").onclick = logout;
  const menu = MENUS[S.me.role] || [];
  $("#nav").innerHTML = `<div class="navcard"><div class="navhead">${esc(S.me.role.replace("_", " "))} workspace</div>${menu.map((m, i) => `<a data-i="${i}">${esc(m[0])}</a>`).join("")}</div>`;
  const open = (i) => { document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.dataset.i == i)); safe(menu[i][1]); };
  document.querySelectorAll("nav a").forEach((a) => (a.onclick = () => open(a.dataset.i)));
  if (menu.length) open(0);
}
boot();
