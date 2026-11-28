"use strict";

const FORMAT = "maintenance-handoff.signed-receipt.v1";
const MAX_SIZE = 128 * 1024;
const signerPattern = /^sha256:[0-9a-f]{64}$/;
const byId = (id) => document.getElementById(id);
const receipt = byId("receipt-json");
const signer = byId("expected-signer");
const check = byId("check-receipt");
let generation = 0;

function clearDetails() {
  byId("receipt-fields").hidden = true;
  byId("receipt-note").hidden = true;
}

function show(outcome, title, message) {
  byId("receipt-status").textContent = title;
  byId("receipt-message").textContent = message;
  byId("receipt-status").closest(".receipt-result").dataset.outcome = outcome;
  clearDetails();
}

function decode(value, size) {
  if (typeof value !== "string") throw new Error("The receipt is missing a key or signature.");
  const result = Uint8Array.from(atob(value), (letter) => letter.charCodeAt(0));
  if (result.byteLength !== size) throw new Error("The receipt key or signature has the wrong length.");
  return result;
}

async function verify(text, expected) {
  if (!crypto.subtle) throw new Error("Open the desk over HTTPS or localhost, or use the offline verifier.");
  if (expected && !signerPattern.test(expected)) throw new Error("Enter a valid SHA-256 signer fingerprint.");
  const encoder = new TextEncoder();
  if (encoder.encode(text).byteLength > MAX_SIZE) throw new Error("This file exceeds the receipt size limit.");
  const packet = JSON.parse(text);
  if (packet?.format !== FORMAT || packet.algorithm !== "Ed25519" || typeof packet.payload !== "string") {
    throw new Error("This file is not a supported publication receipt.");
  }
  const keyBytes = decode(packet.public_key, 32);
  const signature = decode(packet.signature, 64);
  const bytes = encoder.encode(FORMAT + "\n" + packet.payload);
  if (bytes.byteLength > MAX_SIZE || new TextDecoder().decode(bytes) !== FORMAT + "\n" + packet.payload) {
    throw new Error("The signed payload is malformed.");
  }
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", keyBytes));
  const fingerprint = "sha256:" + Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (packet.fingerprint !== fingerprint || (expected && expected !== fingerprint)) {
    throw new Error("The signer fingerprint did not match.");
  }
  let key;
  try {
    key = await crypto.subtle.importKey("raw", keyBytes, "Ed25519", false, ["verify"]);
  } catch {
    throw new Error("This browser cannot verify Ed25519. Use the offline verifier.");
  }
  if (!await crypto.subtle.verify("Ed25519", key, signature, bytes)) {
    throw new Error("The signature failed. The receipt contents may have changed.");
  }
  const payload = JSON.parse(packet.payload);
  if (!payload || typeof payload.handoff_id !== "string" || typeof payload.tracker?.text !== "string") {
    throw new Error("The verified payload has no publication record.");
  }
  return {payload, fingerprint};
}

function showDetails({payload, fingerprint}) {
  const fields = byId("receipt-fields");
  const rows = [
    ["Work order", payload.work_order_id],
    ["Approved revision", payload.review?.revision],
    ["Approved by", payload.review?.accepted_by],
    ["AgntID event", payload.publication?.audit_event_id],
    ["Tracker note", payload.tracker?.note_id],
    ["Signer", fingerprint],
  ];
  fields.replaceChildren(...rows.flatMap(([label, value]) => {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = label;
    description.textContent = String(value ?? "—");
    return [term, description];
  }));
  fields.hidden = false;
  byId("receipt-note").textContent = payload.tracker.text;
  byId("receipt-note").hidden = false;
}

function markReady() {
  generation += 1;
  check.disabled = !receipt.value.trim();
  show("ready", "Receipt ready to check", "Choose Check signature to verify the current file.");
}

async function verifyCurrent() {
  const attempt = ++generation;
  const expected = signer.value.trim().toLowerCase();
  check.disabled = true;
  show("ready", "Checking signature", "Reading the signed payload.");
  try {
    const result = await verify(receipt.value, expected);
    if (attempt !== generation) return;
    show(expected ? "valid" : "unconfirmed", expected ? "Receipt verified" : "Signature valid · signer unconfirmed",
      expected ? "The file matches the expected signer and the signed contents are intact." :
        "Compare the fingerprint with one you obtained independently before relying on this receipt.");
    showDetails(result);
  } catch (error) {
    if (attempt === generation) show("invalid", "Receipt rejected",
      error instanceof SyntaxError ? "Load a complete signed receipt JSON file." : error.message);
  } finally {
    if (attempt === generation) check.disabled = !receipt.value.trim();
  }
}

byId("receipt-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const attempt = ++generation;
  event.target.value = "";
  if (file.size > MAX_SIZE) {
    receipt.value = "";
    check.disabled = true;
    show("invalid", "Receipt rejected", "This file exceeds the receipt size limit.");
    return;
  }
  try {
    const text = await file.text();
    if (attempt !== generation) return;
    receipt.value = text;
    markReady();
  } catch {
    if (attempt === generation) show("invalid", "Receipt rejected", "The browser could not read this file.");
  }
});

byId("use-desk").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/receipt-signer");
    if (!response.ok) throw new Error();
    const {fingerprint} = await response.json();
    if (!signerPattern.test(fingerprint)) throw new Error();
    signer.value = fingerprint;
    markReady();
  } catch {
    ++generation;
    check.disabled = !receipt.value.trim();
    show("invalid", "Desk fingerprint unavailable", "Sign in to the issuing desk or enter a fingerprint you received separately.");
  }
});
receipt.addEventListener("input", markReady);
signer.addEventListener("input", markReady);
check.addEventListener("click", verifyCurrent);
