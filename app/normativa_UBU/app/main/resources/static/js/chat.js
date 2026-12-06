(() => {
  const historyMenu = document.getElementById("chat-history");
  if (historyMenu && window.matchMedia("(max-width: 767px)").matches) {
    const view = new URLSearchParams(window.location.search);
    historyMenu.open = !view.has("consulta") && (view.has("history_user") || view.has("page"));
  }

  function renderTrace(trace, fragments) {
    if (!trace) return;
    const list = trace.querySelector("[data-trace-list]");
    const template = trace.querySelector("[data-trace-item]");
    const labels = trace.querySelector("[data-trace-labels]").dataset;
    list.replaceChildren();
    trace.hidden = !fragments.length;
    const sources = new Map();
    for (const fragment of fragments) {
      const row = template.content.cloneNode(true);
      const metadata = fragment.metadata || {};
      const title = fragment.title || metadata.title || fragment.filename || metadata.filename;
      const score = typeof fragment.similitud === "number"
        ? `${labels.score} ${fragment.similitud.toFixed(4)}`
        : "";
      const description = [`${labels.chunk} ${fragment.ranking}`, title, score];
      row.querySelector("[data-trace-title]").textContent = description.filter(Boolean).join(" \u00b7 ");
      const marker = row.querySelector("[data-trace-status]");
      marker.textContent = fragment.cited_quotes?.length
        ? marker.dataset.cited
        : fragment.in_context ? marker.dataset.context : "";
      const page = metadata.page ?? metadata.structure?.page;
      const segment = fragment.segment_index ?? metadata.segment_index;
      const sectionPath = metadata.section_path ?? metadata.structure?.section_path;
      row.querySelector("[data-trace-location]").textContent = [
        fragment.filename || metadata.filename,
        Array.isArray(sectionPath) ? sectionPath.join(" / ") : sectionPath,
        page != null ? `${labels.page} ${page}` : "",
        segment != null && segment >= 0 ? `${labels.segment} ${segment}` : "",
      ].filter(Boolean).join(" \u00b7 ");
      row.querySelector("[data-trace-text]").textContent = fragment.chunk || "";
      row.querySelector("[data-trace-metadata]").textContent = JSON.stringify(metadata, null, 2);
      if (fragment.cited_quotes?.length) {
        sources.set(String(fragment.ranking), row.querySelector("details"));
      }
      list.append(row);
    }
    linkCitations(trace.previousElementSibling, trace, sources);
  }

  function linkCitations(answer, trace, sources) {
    if (!answer || !sources.size) return;
    const walker = document.createTreeWalker(answer, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        return node.parentElement.closest("a, pre, code") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    const textNodes = [];
    while (walker.nextNode()) textNodes.push(walker.currentNode);
    for (const node of textNodes) {
      const replacement = document.createDocumentFragment();
      let cursor = 0;
      for (const match of node.textContent.matchAll(/\[(\d{1,3})\]/g)) {
        const source = sources.get(match[1]);
        if (!source) continue;
        replacement.append(node.textContent.slice(cursor, match.index));
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ubu-inline-citation";
        button.textContent = match[0];
        button.setAttribute("aria-label", `${trace.querySelector("[data-trace-labels]").dataset.chunk} ${match[1]}`);
        button.addEventListener("click", () => {
          trace.open = true;
          source.open = true;
          source.querySelector("summary").focus();
        });
        replacement.append(button);
        cursor = match.index + match[0].length;
      }
      if (cursor) {
        replacement.append(node.textContent.slice(cursor));
        node.replaceWith(replacement);
      }
    }
  }

  for (const savedAnswer of document.querySelectorAll("[data-history-answer]")) {
    window.ubuRenderMarkdown(savedAnswer, savedAnswer.textContent);
    const savedTrace = savedAnswer.parentElement.querySelector("[data-chat-trace]");
    renderTrace(savedTrace, JSON.parse(savedTrace.querySelector("[data-saved-trace]").textContent));
  }

  const form = document.getElementById("rag-chat-form");
  if (!form) return;
  const question = form.elements.question;
  const submit = form.querySelector('[type="submit"]');
  const cancel = form.querySelector("[data-chat-cancel]");
  const status = form.querySelector("[data-chat-status]");
  const spinner = form.querySelector("[data-chat-spinner]");
  const progress = form.querySelector("[data-chat-progress]");
  const answer = document.querySelector("[data-chat-answer]");
  const answerPanel = document.querySelector("[data-chat-answer-panel]");
  const questionPanel = document.querySelector("[data-chat-question-panel]");
  const trace = answerPanel.querySelector("[data-chat-trace]");
  const tr = window.ubuTranslate;
  let activeJob = null;

  function setBusy(busy) {
    submit.disabled = busy;
    question.readOnly = busy;
    cancel.hidden = !busy || activeJob === null;
  }

  function showProgress(message) {
    if (status.textContent !== message) status.textContent = message;
    spinner.hidden = false;
    progress.hidden = false;
  }

  function finish() {
    spinner.hidden = true;
    progress.hidden = true;
    setBusy(false);
  }

  async function request(url, body) {
    const response = await fetch(url, {
      method: body ? "POST" : "GET",
      headers: { Accept: "application/json" },
      body,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw new Error(data?.error || tr("rag.unexpected_error"));
    }
    return data;
  }

  function jobUrl(pattern, job) {
    return pattern.replace(/\/0$/, `/${job}`);
  }

  async function track(job) {
    activeJob = job;
    cancel.disabled = false;
    setBusy(true);
    try {
      while (true) {
        const data = await request(jobUrl(form.dataset.statusUrl, job));
        if (data.status === "queued" || data.status === "running") {
          showProgress(data.message || tr("rag.querying"));
          cancel.disabled ||= Boolean(data.cancel_requested);
          await new Promise((resolve) => window.setTimeout(resolve, 900));
          continue;
        }
        if (data.status === "done") {
          if (form.dataset.historyUrl && data.result?.consulta_id) {
            const url = new URL(form.dataset.historyUrl, window.location.href);
            url.searchParams.set("consulta", data.result.consulta_id);
            url.hash = "rag-chat-form";
            window.location.assign(url);
            return;
          }
          answerPanel.hidden = false;
          window.ubuRenderMarkdown(answer, data.result?.answer || tr("rag.no_answer"));
          renderTrace(trace, data.result?.retrieved || []);
          status.textContent = tr("rag.done");
        } else if (data.status === "cancelled") {
          status.textContent = tr("rag.cancelled");
        } else {
          status.textContent = data.error || data.message || tr("rag.failed");
        }
        break;
      }
    } catch (error) {
      status.textContent = error.message || tr("rag.status_error");
    } finally {
      activeJob = null;
      finish();
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    if (!question.value.trim()) {
      status.textContent = tr("rag.empty_question");
      question.focus();
      return;
    }

    answerPanel.hidden = true;
    answer.replaceChildren();
    renderTrace(trace, []);
    setBusy(true);
    showProgress(tr("rag.sending"));
    try {
      const data = await request(form.action, new FormData(form));
      questionPanel.querySelector("[data-chat-question]").textContent = question.value.trim();
      questionPanel.hidden = false;
      await track(data.job_id);
    } catch (error) {
      status.textContent = error.message || tr("rag.unexpected_error");
      finish();
    }
  });

  cancel.addEventListener("click", async () => {
    const job = activeJob;
    if (job === null) return;
    cancel.disabled = true;
    const body = new FormData();
    const csrf = form.elements.csrf_token;
    if (csrf) body.set(csrf.name, csrf.value);

    try {
      await request(jobUrl(form.dataset.cancelUrl, job), body);
    } catch (error) {
      if (activeJob === job) {
        status.textContent = error.message || tr("rag.cancel_error");
        cancel.disabled = false;
      }
    }
  });

  async function resume() {
    setBusy(true);
    const url = new URL(form.dataset.activeUrl, window.location.href);
    url.searchParams.set("conversation_id", form.elements.conversation_id?.value || "0");
    const data = await request(url).catch(() => null);
    if (data?.job_id) {
      showProgress(tr("rag.querying"));
      await track(data.job_id);
    } else {
      setBusy(false);
    }
  }

  resume();
})();
