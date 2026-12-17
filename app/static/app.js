// =====================================================================
// Frontend til PIM (hjemmesiden).
// Siden indeholder ingen forretningslogik - den kalder blot API'et
// (de samme endpoints som på /docs) og viser svarene.
// =====================================================================

// "use strict" fanger almindelige fejl i JavaScript
"use strict";

// ---------------------------------------------------------------------
// Hjælpefunktioner
// ---------------------------------------------------------------------

// Kort genvej til at finde et element på siden ud fra dets id
const $ = (id) => document.getElementById(id);

// Gør tekst sikker at indsætte i HTML (så fx "<script>" i et produktnavn ikke køres)
function esc(value) {
  // null/undefined vises som en tankestreg
  if (value === null || value === undefined || value === "") return "–";
  // Erstat de tegn, der har betydning i HTML
  return String(value)
    // & først, ellers ødelægges de andre erstatninger
    .replace(/&/g, "&amp;")
    // Mindre-end
    .replace(/</g, "&lt;")
    // Større-end
    .replace(/>/g, "&gt;")
    // Anførselstegn
    .replace(/"/g, "&quot;");
}

// Viser en kort besked nederst på skærmen i 3,5 sekunder
function toast(message, isError = false) {
  // Find besked-elementet
  const el = $("toast");
  // Sæt teksten
  el.textContent = message;
  // Rød hvis det er en fejl
  el.classList.toggle("error", isError);
  // Vis beskeden
  el.classList.remove("hidden");
  // Fjern en eventuel tidligere timer
  clearTimeout(toast.timer);
  // Skjul igen efter 3,5 sekunder
  toast.timer = setTimeout(() => el.classList.add("hidden"), 3500);
}

// Kalder API'et og returnerer svaret som JavaScript-objekt. Kaster fejl ved fejlsvar.
async function api(path, options = {}) {
  // Send forespørgslen; body laves om til JSON-tekst
  const response = await fetch(path, {
    // Metode (GET, POST, PATCH ...)
    method: options.method || "GET",
    // Fortæl serveren at vi sender JSON
    headers: { "Content-Type": "application/json" },
    // Data der sendes med (kun hvis der er nogen)
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  // Læs svaret som JSON
  const data = await response.json().catch(() => ({}));
  // Hvis serveren svarede med en fejl, kastes den med serverens forklaring
  if (!response.ok) {
    // Vores domænefejl har "detail" som tekst; FastAPI's valideringsfejl har en liste
    const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    // Kast fejlen
    throw new Error(detail || `Fejl ${response.status}`);
  }
  // Returnér data
  return data;
}

// Venter et øjeblik. Outbox-relay'en kører i baggrunden EFTER svaret er sendt,
// så vi giver den tid til at validere og synkronisere, før vi henter status igen.
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Henter brugernavnet fra feltet i topbjælken
const currentUser = () => $("current-user").value.trim() || "ukendt";

// Laver et farvet statusmærke ud fra en status-tekst
function badge(status) {
  // Hvilken farve hver status skal have
  const colors = { VALID: "ok", SUCCEEDED: "ok", NOT_VALIDATED: "warn", PENDING: "neutral", INVALID: "bad", FAILED: "bad" };
  // Danske tekster til visning
  const labels = { VALID: "Valideret", SUCCEEDED: "Synkroniseret", NOT_VALIDATED: "Afventer", PENDING: "Ikke synkroniseret", INVALID: "Mangler information", FAILED: "Fejlet" };
  // Byg HTML for mærket
  return `<span class="badge ${colors[status] || "neutral"}">${esc(labels[status] || status)}</span>`;
}

// Formaterer et ISO-tidspunkt til dansk visning
function formatTime(iso) {
  // Intet tidspunkt -> tankestreg
  if (!iso) return "–";
  // Lav om til dansk dato og klokkeslæt
  return new Date(iso).toLocaleString("da-DK");
}

// Laver tekstfeltets linjer "materiale, mængde, enhed" om til BOM-objekter
function parseBom(text) {
  // Split i linjer, fjern tomme linjer
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((line) => {
    // Split linjen ved komma eller semikolon
    const [material, quantity, unit] = line.split(/[,;]/).map((s) => s.trim());
    // Byg objektet; mængden laves om til tal (dansk komma tillades)
    return { material, quantity: Number(String(quantity).replace(",", ".")), unit };
  });
}

// Laver BOM-objekter om til tekst, fx "Plastik, 120, g"
const bomToText = (bom) => bom.map((l) => `${l.material}, ${l.quantity}, ${l.unit}`).join("\n");

// ---------------------------------------------------------------------
// Navigation mellem faner
// ---------------------------------------------------------------------

// Hvilken funktion der henter data for hver fane
const loaders = {
  // Dashboard
  dashboard: loadDashboard,
  // Produktliste
  products: loadProducts,
  // Registrering har intet at hente
  register: () => {},
  // Leverandøranmodninger
  requests: loadRequests,
  // Legacy-systemer
  legacy: loadLegacy,
};

// Viser en fane og henter dens data
function showTab(name) {
  // Markér den rigtige knap som aktiv
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  // Vis den rigtige sektion og skjul de andre
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  // Hent data (fejl vises som toast)
  Promise.resolve(loaders[name]()).catch((e) => toast(e.message, true));
}

// ---------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------
async function loadDashboard() {
  // Hent tal fra API'et
  const d = await api("/dashboard");
  // Liste af nøgletal: [tal, tekst]
  const kpis = [
    // Antal produkter
    [d.products_total, "Produkter i alt"],
    // Validerede
    [d.by_validation_status.VALID, "Validerede"],
    // Fejlede valideringer
    [d.by_validation_status.INVALID, "Mangler information"],
    // Afventer
    [d.by_validation_status.NOT_VALIDATED, "Afventer validering"],
    // Synkroniseret til AX
    [d.sync.AX.SUCCEEDED || 0, "Synkroniseret til AX"],
    // Synkroniseret til Product Tool
    [d.sync.PRODUCT_TOOL.SUCCEEDED || 0, "Synkroniseret til Product Tool"],
    // Ventende events (bør være 0)
    [d.outbox_pending_events, "Ventende events i outbox"],
  ];
  // Byg HTML for nøgletallene
  $("kpis").innerHTML = kpis.map(([v, l]) => `<div class="kpi"><div class="value">${esc(v)}</div><div class="label">${esc(l)}</div></div>`).join("");
  // Fejlede synkroniseringer: tabel, eller en besked hvis der ingen er
  $("failed-syncs").innerHTML = d.failed_syncs.length
    // Tabel
    ? table(["SKU", "System", "Forsøg", "Fejl"], d.failed_syncs.map((f) => [esc(f.sku), esc(f.system), esc(f.failed_attempts), esc(f.last_error)]))
    // Ingen fejl
    : `<p class="muted">Ingen fejl 🎉</p>`;
  // Senest slettede produkter
  $("recently-deleted").innerHTML = d.recently_deleted.length
    // Tabel
    ? table(
        // Overskrifter
        ["Tidspunkt", "SKU", "Navn", "Slettet af", "Årsag"],
        // Rækker
        d.recently_deleted.map((r) => [esc(formatTime(r.occurred_at)), esc(r.sku), esc(r.name), esc(r.deleted_by), esc(r.reason)]),
      )
    // Ingen sletninger
    : `<p class="muted">Ingen produkter er slettet.</p>`;
  // Højeste risiko
  $("highest-risk").innerHTML = d.highest_risk.length
    // Tabel
    ? `<p class="muted">${esc(d.high_risk_total)} produkt(er) over modellens grænse · model ${esc(d.risk_model_version)}. Scoren prioriterer kun - koordinatoren beslutter.</p>` +
      table(["SKU", "Risiko", "Vurdering"], d.highest_risk.map((r) => [esc(r.sku), esc(formatRisk(r.risk_score)), riskLabel(r.high_risk)]))
    // Ingen vurderede produkter
    : `<p class="muted">Ingen risikovurderinger endnu.</p>`;
}

// Viser en risikoscore (0-1) som procent, fx 0.6234 -> "62 %"
function formatRisk(score) {
  // Ingen score -> tankestreg
  return score === null || score === undefined ? "–" : `${Math.round(score * 100)} %`;
}

// Tekst for om scoren er over modellens grænse (tekst, så det ikke kun vises med farve)
function riskLabel(high) {
  // Ukendt
  if (high === null || high === undefined) return "–";
  // Høj eller normal
  return high ? "<strong>Høj risiko</strong>" : "Normal";
}

// Bygger en simpel HTML-tabel ud fra overskrifter og rækker (cellerne skal allerede være escaped)
function table(headers, rows, rowAttrs = () => "") {
  // Overskriftsrække
  const head = `<tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr>`;
  // Datarækker; rowAttrs kan tilføje fx klik-information til en række
  const body = rows.map((r, i) => `<tr ${rowAttrs(i)}>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  // Samlet tabel
  return `<table><thead>${head}</thead><tbody>${body}</tbody></table>`;
}

// ---------------------------------------------------------------------
// Produktliste
// ---------------------------------------------------------------------
async function loadProducts() {
  // Hent alle produkter
  const products = await api("/products");
  // Ingen produkter -> besked
  if (!products.length) {
    // Vis besked
    $("product-table").innerHTML = `<p class="muted">Ingen produkter endnu. Registrér et under "Registrér produkt".</p>`;
    // Stop
    return;
  }
  // Byg tabellen; hver række kan klikkes for at åbne detaljer
  $("product-table").innerHTML = table(
    // Kolonneoverskrifter
    ["SKU", "Navn", "Leverandør", "Validering", "Mangler", "AX", "Product Tool"],
    // Én række pr. produkt
    products.map((p) => [
      // SKU
      esc(p.sku),
      // Navn
      esc(p.name),
      // Leverandør
      esc(p.supplier_id),
      // Valideringsstatus
      badge(p.validation_status),
      // Manglende felter
      esc(p.missing_fields.join(", ")),
      // AX-status
      badge(p.sync_status.AX.state),
      // Product Tool-status
      badge(p.sync_status.PRODUCT_TOOL.state),
    ]),
    // Gem produktets id på rækken, så vi ved hvilket produkt der klikkes på
    (i) => `class="clickable" data-product-id="${esc(products[i].product_id)}"`,
  );
}

// ---------------------------------------------------------------------
// Registrering
// ---------------------------------------------------------------------
async function registerProduct(event) {
  // Forhindr at browseren genindlæser siden
  event.preventDefault();
  // Læs formularens felter
  const form = new FormData(event.target);
  // Hjælper: tom tekst sendes som null (så valideringen opdager at feltet mangler)
  const val = (name) => (form.get(name) || "").trim() || null;
  // Byg data til API'et
  const body = {
    // SKU
    sku: val("sku"),
    // Leverandør
    supplier_id: val("supplier_id"),
    // Hvem
    registered_by: currentUser(),
    // Navn
    name: val("name"),
    // Land med store bogstaver
    origin_country: val("origin_country")?.toUpperCase() || null,
    // Toldkode
    customs_code: val("customs_code"),
    // Stykliste
    bom: parseBom(form.get("bom") || ""),
    // Deadline: datoen sat til kl. 23:59 dansk tid, eller null (= 30 dage)
    edit_deadline: val("edit_deadline") ? new Date(`${val("edit_deadline")}T23:59:00`).toISOString() : null,
  };
  // Forsøg at registrere
  try {
    // Send til API'et
    const { product_id } = await api("/products", { method: "POST", body });
    // Ryd formularen
    event.target.reset();
    // Giv besked
    toast(`Produkt ${body.sku} registreret – valideres og synkroniseres...`);
    // Vent på at baggrundsarbejdet bliver færdigt
    await pause(700);
    // Gå til produktlisten
    showTab("products");
    // Åbn det nye produkt
    openProduct(product_id);
  } catch (e) {
    // Vis fejlen (fx dublet-SKU)
    toast(e.message, true);
  }
}

// ---------------------------------------------------------------------
// Import fra Excel
// ---------------------------------------------------------------------
async function importExcel(event) {
  // Forhindr at browseren genindlæser siden
  event.preventDefault();
  // Formularen
  const formEl = event.target;
  // Den valgte fil
  const file = formEl.file.files[0];
  // Ingen fil valgt
  if (!file) return;
  // Byg en formular med filen og brugernavnet (upload kan ikke sendes som JSON)
  const data = new FormData();
  // Filen
  data.append("file", file);
  // Hvem der indlæser
  data.append("registered_by", currentUser());
  // Knappen deaktiveres, mens filen behandles
  const button = formEl.querySelector("button");
  // Deaktivér
  button.disabled = true;
  // Vis at der arbejdes
  $("import-result").innerHTML = `<p class="muted">Indlæser ${esc(file.name)}...</p>`;
  // Forsøg at uploade
  try {
    // Send filen; browseren sætter selv den rigtige Content-Type
    const response = await fetch("/products/import", { method: "POST", body: data });
    // Læs svaret
    const result = await response.json().catch(() => ({}));
    // Fejl for hele filen (fx forkert filtype eller manglende kolonner)
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : `Fejl ${response.status}`);
    // Opsummering
    const summary = `<p><strong>${result.created}</strong> produkt(er) oprettet, <strong>${result.failed}</strong> række(r) med fejl.</p>`;
    // Ukendte kolonner, der blev sprunget over
    const ignored = result.ignored_columns.length
      // Nævn dem
      ? `<p class="muted">Kolonner der blev sprunget over: ${esc(result.ignored_columns.join(", "))}</p>`
      // Ellers intet
      : "";
    // Tabel med resultat pr. række
    const rows = table(
      // Overskrifter
      ["Række", "SKU", "Resultat", "Fejl"],
      // Én linje pr. række i filen
      result.rows.map((r) => [
        // Rækkenummer i Excel
        esc(r.row),
        // SKU
        esc(r.sku ?? ""),
        // Oprettet eller fejl
        r.status === "oprettet" ? `<span class="badge ok">Oprettet</span>` : `<span class="badge bad">Fejl</span>`,
        // Fejlbesked
        esc(r.error ?? ""),
      ]),
    );
    // Vis resultatet
    $("import-result").innerHTML = summary + ignored + rows;
    // Ryd filvælgeren
    formEl.reset();
    // Giv besked
    toast(`${result.created} produkt(er) indlæst fra Excel`, result.created === 0);
  } catch (e) {
    // Vis fejlen
    $("import-result").innerHTML = `<p class="muted">${esc(e.message)}</p>`;
    // Og som besked
    toast(e.message, true);
  } finally {
    // Knappen kan bruges igen
    button.disabled = false;
  }
}

// ---------------------------------------------------------------------
// Produktdetaljer (sidepanel)
// ---------------------------------------------------------------------
async function openProduct(productId) {
  // Hent produktet og ændringsloggen samtidig
  const [p, log] = await Promise.all([api(`/products/${productId}`), api(`/products/${productId}/changelog`)]);
  // Linjer til synkroniseringstabellen
  const syncRows = Object.entries(p.sync_status).map(([system, s]) => [
    // System
    esc(system),
    // Status
    badge(s.state),
    // Seneste forsøg
    esc(formatTime(s.last_attempt_at)),
    // Fejl i træk
    esc(s.failed_attempts),
    // Fejlbesked
    esc(s.last_error),
  ]);
  // Linjer til ændringsloggen (nyeste først)
  const logRows = [...log].reverse().map((e) => [
    // Tidspunkt
    esc(formatTime(e.changed_at)),
    // Hvem
    esc(e.changed_by),
    // Felt ("*" = hele produktet)
    esc(e.changed_field === "*" ? "(oprettet)" : e.changed_field),
    // Før
    esc(e.old_value),
    // Efter
    esc(e.new_value),
    // Hvorfor
    esc(e.reason),
  ]);
  // Byg panelets HTML
  $("detail-body").innerHTML = `
    <h1>${esc(p.name)} <span class="muted">SKU ${esc(p.sku)}</span></h1>
    <div class="card">
      <dl>
        <dt>Validering</dt><dd>${badge(p.validation_status)}</dd>
        <dt>Mangler</dt><dd>${esc(p.missing_fields.join(", "))}</dd>
        <dt>Leverandør</dt><dd>${esc(p.supplier_id)}</dd>
        <dt>Oprindelsesland</dt><dd>${esc(p.origin_country)}</dd>
        <dt>Toldkode</dt><dd>${esc(p.customs_code)}</dd>
        <dt>Stykliste</dt><dd>${p.bom.length ? p.bom.map((l) => esc(`${l.material}: ${l.quantity} ${l.unit}`)).join("<br>") : "–"}</dd>
        <dt>Redigeringsdeadline</dt><dd>${esc(formatTime(p.edit_deadline))}</dd>
        <dt>Risikoscore</dt><dd>${esc(formatRisk(p.risk_score))} ${p.high_risk === null ? "" : `(${riskLabel(p.high_risk)})`}${p.risk_model_version ? ` <span class="muted">· ${esc(p.risk_model_version)}</span>` : ""}</dd>
      </dl>
      <div class="actions">
        <button class="secondary" data-action="validate">Validér igen</button>
        <button class="secondary" data-action="sync">Synkronisér igen</button>
        <button class="danger" data-action="delete">Slet produkt</button>
      </div>
    </div>

    <div class="card"><h2>Synkronisering</h2>${table(["System", "Status", "Seneste forsøg", "Fejl i træk", "Fejlbesked"], syncRows)}</div>

    <form id="change-form" class="card form">
      <h2 class="wide">Ret produktdata</h2>
      <label>Felt
        <select name="field">
          <option value="name">Navn</option>
          <option value="supplier_id">Leverandør</option>
          <option value="origin_country">Oprindelsesland</option>
          <option value="customs_code">Toldkode</option>
          <option value="bom">Stykliste (BOM)</option>
        </select>
      </label>
      <label>Årsag * <input name="reason" required placeholder="Fx: Leverandøren har sendt korrekt toldkode"></label>
      <label class="wide">Ny værdi (stykliste: én linje pr. materiale "materiale, mængde, enhed")
        <textarea name="value" rows="3"></textarea>
      </label>
      <label class="check wide"><input type="checkbox" name="extended"> Jeg har udvidede rettigheder (må rette efter deadline)</label>
      <div class="wide"><button type="submit">Gem ændring</button></div>
    </form>

    <div class="card"><h2>Ændringslog – hvem har ændret hvad?</h2>${table(["Tidspunkt", "Bruger", "Felt", "Før", "Efter", "Årsag"], logRows)}</div>

    <form id="delete-form" class="card form danger-zone">
      <h2 class="wide">Slet produkt</h2>
      <p class="wide muted">Kun til produkter, der er registreret ved en fejl. Produktet fjernes også fra AX og Product Tool,
        og leverandøranmodninger om det slettes. Sletningen kan ikke fortrydes, men vises på dashboardet med bruger og årsag.</p>
      <label class="wide">Årsag * <input name="reason" required placeholder="Fx: Registreret med forkert SKU"></label>
      <label class="check wide"><input type="checkbox" name="extended"> Jeg har udvidede rettigheder (må slette efter deadline)</label>
      <div class="wide"><button type="submit" class="danger">Slet produkt</button></div>
    </form>
  `;
  // Gem SKU'en på panelet, så sletningen kan nævne den i bekræftelsen
  $("detail-body").dataset.sku = p.sku;
  // Gem produktets id og data på panelet, så knapperne ved hvilket produkt det drejer sig om
  $("detail-body").dataset.productId = productId;
  // Gem styklisten som tekst, så den kan sættes ind når man vælger "Stykliste"
  $("detail-body").dataset.bomText = bomToText(p.bom);
  // Udfyld "ny værdi" med den nuværende værdi for det valgte felt
  fillCurrentValue(p);
  // Når man skifter felt, opdateres "ny værdi" med feltets nuværende værdi
  $("change-form").field.addEventListener("change", () => fillCurrentValue(p));
  // Vis panelet
  $("detail-overlay").classList.remove("hidden");
}

// Sætter det valgte felts nuværende værdi ind i tekstfeltet (så man kan rette i den)
function fillCurrentValue(p) {
  // Formularen
  const form = $("change-form");
  // Det valgte felt
  const field = form.field.value;
  // Styklisten vises som tekstlinjer, andre felter som de er
  form.value.value = field === "bom" ? bomToText(p.bom) : p[field] || "";
}

// Sender en ændring fra formularen i panelet
async function changeProduct(event) {
  // Forhindr genindlæsning
  event.preventDefault();
  // Formularen
  const form = event.target;
  // Produktets id
  const productId = $("detail-body").dataset.productId;
  // Det valgte felt
  const field = form.field.value;
  // Værdien: styklisten laves om til objekter, ellers bruges teksten
  const value = field === "bom" ? parseBom(form.value.value) : form.value.value.trim() || null;
  // Forsøg at gemme
  try {
    // Send til API'et
    await api(`/products/${productId}`, {
      // PATCH = delvis ændring
      method: "PATCH",
      // Data
      body: { field, value, changed_by: currentUser(), reason: form.reason.value, has_extended_rights: form.extended.checked },
    });
    // Giv besked
    toast("Ændring gemt – valideres og synkroniseres igen...");
    // Vent på baggrundsarbejdet
    await pause(700);
    // Genindlæs panelet og listen
    await Promise.all([openProduct(productId), loadProducts()]);
  } catch (e) {
    // Vis fejlen (fx deadline overskredet)
    toast(e.message, true);
  }
}

// Sletter produktet fra formularen nederst i panelet
async function deleteProduct(event) {
  // Forhindr genindlæsning
  event.preventDefault();
  // Formularen
  const form = event.target;
  // Produktets id og SKU
  const { productId, sku } = $("detail-body").dataset;
  // Bed brugeren bekræfte, da sletningen ikke kan fortrydes
  if (!confirm(`Slet produkt ${sku}? Det kan ikke fortrydes.`)) return;
  // Forsøg at slette
  try {
    // Send til API'et
    await api(`/products/${productId}`, {
      // DELETE = slet
      method: "DELETE",
      // Hvem, hvorfor og rettigheder
      body: { deleted_by: currentUser(), reason: form.reason.value, has_extended_rights: form.extended.checked },
    });
    // Luk panelet
    closeProduct();
    // Giv besked
    toast(`Produkt ${sku} er slettet`);
    // Vent på oprydningen i baggrunden (AX, Product Tool, leverandøranmodninger)
    await pause(700);
    // Genindlæs listen
    await loadProducts();
  } catch (e) {
    // Vis fejlen (fx deadline overskredet)
    toast(e.message, true);
  }
}

// Knapperne "Validér igen", "Synkronisér igen" og "Slet produkt"
async function productAction(action) {
  // Produktets id
  const productId = $("detail-body").dataset.productId;
  // "Slet produkt" ruller ned til sletteformularen og sætter markøren i årsagsfeltet
  if (action === "delete") {
    // Formularen nederst i panelet
    const form = $("delete-form");
    // Rul den frem
    form.scrollIntoView({ behavior: "smooth", block: "center" });
    // Markér årsagsfeltet
    form.reason.focus({ preventScroll: true });
    // Stop her
    return;
  }
  // Forsøg handlingen
  try {
    // Validér eller synkronisér
    if (action === "validate") {
      // Kald validering
      const r = await api(`/products/${productId}/validate`, { method: "POST" });
      // Giv besked
      toast(r.valid ? "Valideret ✔" : `Mangler: ${r.missing_fields.join(", ")}`, !r.valid);
    } else {
      // Kald synkronisering til alle systemer
      await api(`/products/${productId}/sync`, { method: "POST", body: { systems: [] } });
      // Giv besked
      toast("Synkronisering sendt");
    }
    // Vent på baggrundsarbejdet
    await pause(700);
    // Genindlæs panelet og listen
    await Promise.all([openProduct(productId), loadProducts()]);
  } catch (e) {
    // Vis fejlen (fx "ikke valideret")
    toast(e.message, true);
  }
}

// Lukker panelet
function closeProduct() {
  // Skjul panelet
  $("detail-overlay").classList.add("hidden");
}

// ---------------------------------------------------------------------
// Leverandøranmodninger
// ---------------------------------------------------------------------
async function loadRequests() {
  // Hent anmodninger
  const requests = await api("/supplier-collaboration/requests");
  // Tabel eller besked
  $("request-table").innerHTML = requests.length
    // Tabel
    ? table(
        // Overskrifter
        ["Oprettet", "SKU", "Leverandør", "Mangler"],
        // Rækker
        requests.map((r) => [esc(formatTime(r.created_at)), esc(r.sku), esc(r.supplier_id), esc(r.missing_fields.join(", "))]),
      )
    // Ingen anmodninger
    : `<p class="muted">Ingen anmodninger – alle produkter er komplette.</p>`;
}

// ---------------------------------------------------------------------
// Legacy-systemer
// ---------------------------------------------------------------------
async function loadLegacy() {
  // Hent begge systemer samtidig
  const [ax, pt] = await Promise.all([api("/legacy/ax"), api("/legacy/product-tool")]);
  // Vis AX som formateret JSON (textContent er sikkert - ingen HTML fortolkes)
  $("legacy-ax").textContent = Object.keys(ax).length ? JSON.stringify(ax, null, 2) : "Tom (simulatoren nulstilles ved genstart)";
  // Vis Product Tool
  $("legacy-pt").textContent = Object.keys(pt).length ? JSON.stringify(pt, null, 2) : "Tom (simulatoren nulstilles ved genstart)";
}

// ---------------------------------------------------------------------
// Kobl knapper og formularer til funktionerne (kører når siden er indlæst)
// ---------------------------------------------------------------------

// Fanerne i topbjælken
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
// "Opdatér"-knapperne
document.querySelectorAll("[data-refresh]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.refresh)));
// Registreringsformularen
$("register-form").addEventListener("submit", registerProduct);
// Excel-import sender filen til API'et
$("import-form").addEventListener("submit", importExcel);
// Klik på en produktrække åbner detaljer (ét lytter-kald for hele tabellen)
$("product-table").addEventListener("click", (e) => {
  // Find den række der blev klikket på
  const row = e.target.closest("tr[data-product-id]");
  // Åbn produktet hvis der blev klikket på en række
  if (row) openProduct(row.dataset.productId).catch((err) => toast(err.message, true));
});
// Ændringsformularen og knapperne i panelet (panelets indhold skiftes, derfor lyttes der på panelet)
$("detail-body").addEventListener("submit", (e) => {
  // Ændringsformularen
  if (e.target.id === "change-form") changeProduct(e);
  // Sletteformularen
  if (e.target.id === "delete-form") deleteProduct(e);
});
// Knapperne "Validér igen"/"Synkronisér igen"/"Slet produkt"
$("detail-body").addEventListener("click", (e) => {
  // Find knappen med data-action
  const button = e.target.closest("[data-action]");
  // Udfør handlingen
  if (button) productAction(button.dataset.action);
});
// Luk-knappen
$("detail-close").addEventListener("click", closeProduct);
// Klik udenfor panelet lukker det
$("detail-overlay").addEventListener("click", (e) => {
  // Kun hvis der klikkes på den mørke baggrund, ikke på selve panelet
  if (e.target.id === "detail-overlay") closeProduct();
});
// Escape-tasten lukker panelet
document.addEventListener("keydown", (e) => {
  // Kun Escape
  if (e.key === "Escape") closeProduct();
});
// Husk brugernavnet mellem besøg (gemmes i browseren)
$("current-user").value = localStorage.getItem("pim-user") || $("current-user").value;
// Gem brugernavnet når det ændres
$("current-user").addEventListener("change", () => localStorage.setItem("pim-user", currentUser()));
// Start på dashboardet
showTab("dashboard");
