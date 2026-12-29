import "@fontsource-variable/newsreader/wght.css";
import "@fontsource-variable/newsreader/wght-italic.css";
import "@fontsource-variable/inter/wght.css";
import "@fontsource-variable/jetbrains-mono/wght.css";

const MAX_ERROR_CHARS = 20_000;
const REQUEST_TIMEOUT_MS = 90_000;

const EXAMPLES = {
  python: {
    error: [
      "Traceback (most recent call last):",
      '  File "/home/dev/kasir/app.py", line 3, in <module>',
      "    import requests",
      "ModuleNotFoundError: No module named 'requests'",
    ].join("\n"),
    command: "python app.py",
  },
  node: {
    error: [
      "TypeError: Cannot read properties of undefined (reading 'map')",
      "    at renderDaftar (/home/dev/toko/src/app.js:42:18)",
      "    at Object.init (/home/dev/toko/src/app.js:12:5)",
    ].join("\n"),
    command: "npm run dev",
  },
  git: {
    error: "fatal: not a git repository (or any of the parent directories): .git",
    command: "git status",
  },
  docker: {
    error:
      "Error response from daemon: driver failed programming external connectivity on endpoint web: Bind for 0.0.0.0:3000 failed: port is already allocated",
    command: "docker compose up",
  },
};

const MODEL_LABELS = {
  "gemini-3.5-flash-lite": "Gemini Flash Lite",
  "gemini-3.8-flash": "Gemini Flash",
};

const numberFormat = new Intl.NumberFormat("id-ID");

const form = document.getElementById("translate-form");
const textarea = document.getElementById("error_text");
const commandInput = document.getElementById("command");
const langSelect = document.getElementById("lang");
const modelSelect = document.getElementById("model");
const terminalShell = document.getElementById("terminal-shell");
const charCount = document.getElementById("char-count");
const fieldError = document.getElementById("error_text_error");
const formError = document.getElementById("form-error");
const formErrorText = document.getElementById("form-error-text");
const submitButton = document.getElementById("submit-button");
const submitSpinner = document.getElementById("submit-spinner");
const clearButton = document.getElementById("clear-button");
const retryButton = document.getElementById("retry-button");
const exampleButtons = Array.from(document.querySelectorAll("[data-example]"));

const resultPanel = document.getElementById("result-panel");
const resultEmpty = document.getElementById("result-empty");
const resultLoading = document.getElementById("result-loading");
const resultContent = document.getElementById("result-content");
const resultError = document.getElementById("result-error");
const resultHeading = document.getElementById("result-heading");
const resultMeta = document.getElementById("result-meta");
const resultMetaText = document.getElementById("result-meta-text");
const resultArticle = document.getElementById("result-article");
const resultSummary = document.getElementById("result-summary");
const resultCause = document.getElementById("result-cause");
const resultSteps = document.getElementById("result-steps");
const resultExampleSection = document.getElementById("result-example-section");
const resultExample = document.getElementById("result-example");
const resultStatus = document.getElementById("result-status");
const copyAllButton = document.getElementById("copy-all");
const copyExampleButton = document.getElementById("copy-example");
const downloadButton = document.getElementById("download-md");
const resultErrorTitle = document.getElementById("result-error-title");
const resultErrorMessage = document.getElementById("result-error-message");

const originalLabels = {
  copyAll: copyAllButton.querySelector("span").textContent,
  copyExample: copyExampleButton.querySelector("span").textContent,
};
const labelTimers = new WeakMap();

let isSubmitting = false;
let currentResult = null;

function setPanelState(state) {
  resultEmpty.hidden = state !== "empty";
  resultLoading.hidden = state !== "loading";
  resultContent.hidden = state !== "result";
  resultError.hidden = state !== "error";
  resultPanel.setAttribute("aria-busy", state === "loading" ? "true" : "false");
}

function updateCharCount() {
  const length = textarea.value.length;
  charCount.textContent = `${numberFormat.format(length)} / ${numberFormat.format(MAX_ERROR_CHARS)}`;
  const over = length > MAX_ERROR_CHARS;
  charCount.classList.toggle("text-rust", over);
  charCount.classList.toggle("text-ink-mute", !over);
}

function clearValidation() {
  fieldError.hidden = true;
  fieldError.textContent = "";
  formError.hidden = true;
  formErrorText.textContent = "";
  textarea.removeAttribute("aria-invalid");
  terminalShell.classList.remove("border-rust");
  terminalShell.classList.add("border-terminal-line");
}

function showValidationError(message) {
  fieldError.textContent = message;
  fieldError.hidden = false;
  textarea.setAttribute("aria-invalid", "true");
  terminalShell.classList.remove("border-terminal-line");
  terminalShell.classList.add("border-rust");
  formErrorText.textContent = message;
  formError.hidden = false;
  formError.focus();
  resultStatus.textContent = "";
}

function validateInput(rawText) {
  if (!rawText.trim()) {
    return "Tempel dulu pesan error yang ingin dijelaskan.";
  }
  if (rawText.length > MAX_ERROR_CHARS) {
    const length = rawText.length;
    return `Teks error ${numberFormat.format(length)} karakter. Maksimal ${numberFormat.format(
      MAX_ERROR_CHARS,
    )} karakter — potong bagian log yang tidak perlu.`;
  }
  return null;
}

function setLoading(loading) {
  isSubmitting = loading;
  submitButton.disabled = loading;
  submitButton.setAttribute("aria-busy", loading ? "true" : "false");
  submitSpinner.hidden = !loading;
  form.setAttribute("aria-busy", loading ? "true" : "false");
  clearButton.disabled = loading;
  exampleButtons.forEach((button) => {
    button.disabled = loading;
  });
}

function focusIfMobile(element) {
  const isMobile = window.matchMedia("(max-width: 1023px)").matches;
  element.focus({ preventScroll: isMobile });
  if (isMobile) {
    resultPanel.scrollIntoView({ block: "start" });
  }
}

function renderResult(result, meta, lang) {
  const summary = typeof result.summary === "string" ? result.summary.trim() : "";
  const cause = typeof result.cause === "string" ? result.cause.trim() : "";
  const steps = Array.isArray(result.steps)
    ? result.steps.filter((step) => typeof step === "string" && step.trim()).map((step) => step.trim())
    : [];
  const example = typeof result.example === "string" ? result.example.trim() : "";

  currentResult = { summary, cause, steps, example, lang };
  resultStatus.textContent = "";
  resultArticle.lang = lang === "en" ? "en" : "id";

  resultSummary.textContent = summary;
  resultCause.textContent = cause;

  resultSteps.replaceChildren();
  steps.forEach((step, index) => {
    const item = document.createElement("li");
    item.className = "flex gap-3";

    const badge = document.createElement("span");
    badge.className =
      "mt-0.5 grid size-6 shrink-0 place-items-center rounded-md bg-forest-tint font-mono text-xs font-semibold text-forest";
    badge.setAttribute("aria-hidden", "true");
    badge.textContent = String(index + 1);

    const text = document.createElement("p");
    text.className = "text-[15px] leading-relaxed text-ink-soft";
    text.textContent = step;

    item.append(badge, text);
    resultSteps.append(item);
  });

  if (example) {
    resultExample.textContent = example;
    resultExampleSection.hidden = false;
  } else {
    resultExample.textContent = "";
    resultExampleSection.hidden = true;
  }

  const notes = [];
  if (meta && Number(meta.redactions) > 0) {
    notes.push(`${numberFormat.format(Number(meta.redactions))} rahasia disensor`);
  }
  if (meta && meta.truncated) {
    notes.push(
      `log dipotong ke ${numberFormat.format(Number(meta.sent_chars) || 0)} dari ${numberFormat.format(
        Number(meta.original_chars) || 0,
      )} karakter`,
    );
  }
  if (meta && meta.model) {
    notes.push(MODEL_LABELS[meta.model] || String(meta.model));
  }
  if (meta && Number.isFinite(Number(meta.redactions)) && Number(meta.redactions) === 0) {
    notes.push("tidak ada rahasia terdeteksi");
  }
  resultMetaText.textContent = notes.join(" · ");
  resultMeta.hidden = notes.length === 0;
}

function resultToMarkdown(result) {
  if (!result) return "";
  const lines = ["# Terjemahan Error", "", "## Ringkasan", result.summary, "", "## Penyebab", result.cause, "", "## Cara memperbaiki"];
  result.steps.forEach((step, index) => {
    lines.push(`${index + 1}. ${step}`);
  });
  if (result.example) {
    const fence = result.example.includes("```") ? "````" : "```";
    lines.push("", "## Contoh perbaikan", "", `${fence}`, result.example, fence);
  }
  lines.push("");
  return lines.join("\n");
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // jatuh ke cara lama di bawah
    }
  }
  const helper = document.createElement("textarea");
  helper.value = text;
  helper.setAttribute("readonly", "");
  helper.className = "sr-only";
  document.body.append(helper);
  helper.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  }
  helper.remove();
  return copied;
}

function flashLabel(button, key, temporary, statusMessage) {
  const span = button.querySelector("span");
  const original = originalLabels[key];
  const existing = labelTimers.get(button);
  if (existing) window.clearTimeout(existing);
  span.textContent = temporary;
  resultStatus.textContent = statusMessage;
  const timer = window.setTimeout(() => {
    span.textContent = original;
    resultStatus.textContent = "";
    labelTimers.delete(button);
  }, 1800);
  labelTimers.set(button, timer);
}

class SubmitError extends Error {
  constructor(message, code) {
    super(message);
    this.name = "SubmitError";
    this.code = code;
  }
}

async function requestTranslation(payload) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response;
  try {
    response = await fetch("/api/translate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
  } catch (error) {
    if (error && error.name === "AbortError") {
      throw new SubmitError(
        "Permintaan memakan waktu terlalu lama. Coba lagi, atau potong log yang tidak perlu.",
        "timeout",
      );
    }
    throw new SubmitError(
      "Tidak bisa terhubung ke server. Periksa koneksi internetmu lalu coba lagi.",
      "network",
    );
  } finally {
    window.clearTimeout(timeout);
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok || !data || data.ok !== true) {
    const code = data && data.error && data.error.code ? String(data.error.code) : "unknown";
    const message =
      data && data.error && typeof data.error.message === "string" && data.error.message.trim()
        ? data.error.message
        : "Terjadi kendala saat memproses permintaan. Coba lagi sebentar lagi.";
    throw new SubmitError(message, code);
  }
  return data;
}

function showResultError(error) {
  const code = error && error.code ? error.code : "unknown";
  const message =
    error && error.message
      ? error.message
      : "Terjadi kendala saat memproses permintaan. Coba lagi sebentar lagi.";
  resultErrorMessage.textContent = message;
  retryButton.hidden = code === "not_configured" || code === "invalid_input" || code === "too_large";
  currentResult = null;
  setPanelState("error");
  focusIfMobile(resultErrorTitle);
}

async function handleSubmit() {
  if (isSubmitting) return;

  clearValidation();
  const validationMessage = validateInput(textarea.value);
  if (validationMessage) {
    showValidationError(validationMessage);
    return;
  }

  const payload = {
    error_text: textarea.value,
    lang: langSelect.value,
    model: modelSelect.value,
  };
  const command = commandInput.value.trim();
  if (command) payload.command = command;

  setLoading(true);
  resultStatus.textContent = "";
  setPanelState("loading");

  try {
    const data = await requestTranslation(payload);
    renderResult(data.result || {}, data.meta || {}, payload.lang);
    setPanelState("result");
    focusIfMobile(resultHeading);
  } catch (error) {
    if (error instanceof SubmitError) {
      showResultError(error);
    } else {
      showResultError(
        new SubmitError("Terjadi kendala saat memproses permintaan. Coba lagi sebentar lagi.", "unknown"),
      );
    }
  } finally {
    setLoading(false);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  handleSubmit();
});

textarea.addEventListener("input", () => {
  updateCharCount();
  if (textarea.getAttribute("aria-invalid") === "true") {
    clearValidation();
  }
});

textarea.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    form.requestSubmit();
  }
});

exampleButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const example = EXAMPLES[button.dataset.example];
    if (!example) return;
    textarea.value = example.error;
    commandInput.value = example.command || "";
    updateCharCount();
    clearValidation();
    resultStatus.textContent = "";
    setPanelState("empty");
    textarea.focus();
  });
});

clearButton.addEventListener("click", () => {
  textarea.value = "";
  commandInput.value = "";
  updateCharCount();
  clearValidation();
  resultStatus.textContent = "";
  currentResult = null;
  setPanelState("empty");
  textarea.focus();
});

retryButton.addEventListener("click", () => {
  if (!isSubmitting) form.requestSubmit();
});

copyAllButton.addEventListener("click", async () => {
  if (!currentResult) return;
  const copied = await copyText(resultToMarkdown(currentResult));
  if (copied) {
    flashLabel(copyAllButton, "copyAll", "Tersalin", "Semua hasil disalin ke clipboard.");
  } else {
    resultStatus.textContent = "Gagal menyalin otomatis. Pilih teks hasil secara manual, ya.";
  }
});

copyExampleButton.addEventListener("click", async () => {
  if (!currentResult || !currentResult.example) return;
  const copied = await copyText(currentResult.example);
  if (copied) {
    flashLabel(copyExampleButton, "copyExample", "Tersalin", "Contoh perbaikan disalin ke clipboard.");
  } else {
    resultStatus.textContent = "Gagal menyalin otomatis. Pilih teks contoh secara manual, ya.";
  }
});

downloadButton.addEventListener("click", () => {
  if (!currentResult) return;
  const markdown = resultToMarkdown(currentResult);
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "terjemahan-error.md";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  resultStatus.textContent = "File terjemahan-error.md diunduh.";
});

updateCharCount();
setPanelState("empty");
