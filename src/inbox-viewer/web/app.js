(() => {
  "use strict";

  const STORAGE_KEYS = {
    theme: "inbox_studio_theme",
    sidebarWidth: "inbox_studio_sidebar_w",
    listWidth: "inbox_studio_list_w",
    batchWidth: "inbox_studio_batch_w",
  };

  const AVATAR_PALETTE = [
    "#2563EB",
    "#0D9488",
    "#7C3AED",
    "#DB2777",
    "#EA580C",
    "#0284C7",
    "#059669",
    "#4F46E5",
  ];

  const state = {
    accounts: [],
    filteredAccounts: [],
    selectedAccountIndex: null,
    accountQuery: "",

    // Cache per account index: { version, messages: [], loadedLimit }
    inboxCache: new Map(),
    // Cache per `${index}:${version}:${uid}`: full message detail
    messageCache: new Map(),

    messages: [],
    filteredMessages: [],
    selectedUid: null,
    currentVersion: null,
    messageQuery: "",
    limit: 10,
    viewMode: "html",
    detectedOtp: null,

    loadingAccounts: false,
    loadingInbox: false,
    loadingBody: false,
    inboxError: null,
    bodyError: null,

    inboxAbort: null,
    bodyAbort: null,
    inboxReqId: 0,
    bodyReqId: 0,
    activeDetail: null,

    mode: "inbox",
    batchRunning: false,
    batchAbortControllers: new Set(),
    batchRunId: 0,
    batchResults: new Map(),
    batchFilter: "all",
    batchTotalTargets: 0,
    selectedBatchMailKey: null,
  };

  const els = {
    shell: document.getElementById("app-shell"),
    themeToggle: document.getElementById("theme-toggle"),
    reloadAccountsBtn: document.getElementById("reload-accounts-btn"),
    modeSwitcher: document.getElementById("mode-switcher"),
    accountCountBadge: document.getElementById("account-count-badge"),
    accountSearch: document.getElementById("account-search"),
    accountSearchClear: document.getElementById("account-search-clear"),
    accountFilterMeta: document.getElementById("account-filter-meta"),
    accountList: document.getElementById("account-list"),
    sidebarStatusDot: document.getElementById("sidebar-status-dot"),
    sidebarStatusText: document.getElementById("sidebar-status-text"),

    messagePane: document.querySelector(".message-pane"),
    activeAccountTitle: document.getElementById("active-account-title"),
    activeAccountSub: document.getElementById("active-account-sub"),
    copyActiveEmailBtn: document.getElementById("copy-active-email-btn"),
    limitSelect: document.getElementById("limit-select"),
    refreshInboxBtn: document.getElementById("refresh-inbox-btn"),
    messageSearch: document.getElementById("message-search"),
    messageSearchClear: document.getElementById("message-search-clear"),
    messageFilterMeta: document.getElementById("message-filter-meta"),
    messageErrorBanner: document.getElementById("message-error-banner"),
    messageErrorText: document.getElementById("message-error-text"),
    messageRetryBtn: document.getElementById("message-retry-btn"),
    messageList: document.getElementById("message-list"),

    batchPane: document.getElementById("batch-pane"),
    batchCopyAllBtn: document.getElementById("batch-copy-all-btn"),
    batchSenderInput: document.getElementById("batch-sender-input"),
    batchSenderClear: document.getElementById("batch-sender-clear"),
    batchStartBtn: document.getElementById("batch-start-btn"),
    batchUnreadOnly: document.getElementById("batch-unread-only"),
    batchLimitSelect: document.getElementById("batch-limit-select"),
    batchScopeSelect: document.getElementById("batch-scope-select"),
    batchSummaryBar: document.getElementById("batch-summary-bar"),
    batchProgressBar: document.getElementById("batch-progress-bar"),
    batchKpiScanned: document.getElementById("batch-kpi-scanned"),
    batchKpiMails: document.getElementById("batch-kpi-mails"),
    batchKpiOtps: document.getElementById("batch-kpi-otps"),
    batchKpiErrorsWrap: document.getElementById("batch-kpi-errors-wrap"),
    batchKpiErrors: document.getElementById("batch-kpi-errors"),
    batchFilterBar: document.getElementById("batch-filter-bar"),
    batchResults: document.getElementById("batch-results"),

    readerEmpty: document.getElementById("reader-empty"),
    readerEmptyTitle: document.getElementById("reader-empty-title"),
    readerEmptyDesc: document.getElementById("reader-empty-desc"),
    readerArticle: document.getElementById("reader-article"),
    readerSubject: document.getElementById("reader-subject"),
    viewModeToggle: document.getElementById("view-mode-toggle"),
    copyBodyBtn: document.getElementById("copy-body-btn"),
    readerAvatar: document.getElementById("reader-avatar"),
    readerSenderName: document.getElementById("reader-sender-name"),
    readerSenderEmail: document.getElementById("reader-sender-email"),
    readerTo: document.getElementById("reader-to"),
    readerDate: document.getElementById("reader-date"),
    otpBanner: document.getElementById("otp-banner"),
    otpCode: document.getElementById("otp-code"),
    copyOtpBtn: document.getElementById("copy-otp-btn"),
    readerErrorBanner: document.getElementById("reader-error-banner"),
    readerErrorText: document.getElementById("reader-error-text"),
    readerRetryBtn: document.getElementById("reader-retry-btn"),
    readerSkeleton: document.getElementById("reader-skeleton"),
    readerBodyWrap: document.getElementById("reader-body-wrap"),
    readerHtmlSheet: document.getElementById("reader-html-sheet"),
    readerHtmlFrame: document.getElementById("reader-html-frame"),
    readerPlain: document.getElementById("reader-plain"),
    toastRoot: document.getElementById("toast-root"),
  };

  function hashString(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i += 1) {
      hash = (hash * 31 + str.charCodeAt(i)) >>> 0;
    }
    return hash;
  }

  function avatarColor(seed) {
    return AVATAR_PALETTE[hashString(seed || "mail") % AVATAR_PALETTE.length];
  }

  function initialsFrom(nameOrEmail) {
    const clean = (nameOrEmail || "").trim();
    if (!clean) return "?";
    const local = clean.includes("@") ? clean.split("@")[0] : clean;
    const words = local.replace(/[^a-zA-Z0-9\p{L}\s]/gu, " ").trim().split(/\s+/);
    if (words.length >= 2) {
      return (words[0][0] + words[1][0]).toUpperCase();
    }
    return local.slice(0, 2).toUpperCase();
  }

  function formatRelativeTime(isoString, fallback) {
    if (!isoString) return fallback || "—";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return fallback || "—";
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffMin = Math.floor(diffMs / 60000);
    if (diffMin >= 0 && diffMin < 1) return "Vừa xong";
    if (diffMin >= 1 && diffMin < 60) return `${diffMin} phút trước`;
    if (date.toDateString() === now.toDateString()) {
      return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
    }
    if (date.getFullYear() === now.getFullYear()) {
      return date.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
    }
    return date.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", year: "2-digit" });
  }

  function formatFullDate(isoString, fallback) {
    if (!isoString) return fallback || "—";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return fallback || "—";
    return date.toLocaleString("vi-VN", {
      weekday: "short",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function detectOtp(subject, text) {
    const combined = `${subject || ""}\n${text || ""}`;
    if (!combined.trim()) return null;

    // 1. Contextual match near OTP/verification keywords
    const contextual = combined.match(
      /(?:code|otp|pin|passcode|verification|verify|security\s*code|confirmation\s*code|login\s*code|reset\s*code|one-time|xác\s*minh|xác\s*nhận|mã\s*bảo\s*mật|mã\s*otp|mã\s*số|mã\s*đăng\s*nhập)[^0-9\n]{0,28}?([0-9]{4,8})\b/i
    );
    if (contextual && contextual[1]) {
      return contextual[1];
    }

    // 2. Code before keyword (e.g. "61570619 is your ... code")
    const codeBefore = combined.match(
      /\b([0-9]{4,8})\s+(?:is\s+your|là\s+mã|verification|confirmation|security|otp|passcode|reset)\b/i
    );
    if (codeBefore && codeBefore[1]) {
      return codeBefore[1];
    }

    // 3. Standalone line of 4-8 digits (avoid common years 1900-2099)
    const lineMatch = (text || "").match(/^\s*([0-9]{4,8})\s*$/m);
    if (lineMatch && lineMatch[1]) {
      const code = lineMatch[1];
      if (!(code.length === 4 && (code.startsWith("19") || code.startsWith("20")))) {
        return code;
      }
    }

    // 4. Standalone digits in subject
    const subjectMatch = (subject || "").match(/\b([0-9]{4,8})\b/);
    if (subjectMatch && subjectMatch[1]) {
      const code = subjectMatch[1];
      if (!(code.length === 4 && (code.startsWith("19") || code.startsWith("20")))) {
        return code;
      }
    }
    return null;
  }

  function showToast(message) {
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    els.toastRoot.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(6px)";
      toast.style.transition = "opacity 160ms ease, transform 160ms ease";
      setTimeout(() => toast.remove(), 180);
    }, 2200);
  }

  async function copyText(text, successLabel) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      showToast(successLabel);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(successLabel);
    }
  }

  function setStatus(text, mode = "ok") {
    els.sidebarStatusText.textContent = text;
    els.sidebarStatusDot.classList.remove("is-loading", "is-error");
    if (mode === "loading") els.sidebarStatusDot.classList.add("is-loading");
    if (mode === "error") els.sidebarStatusDot.classList.add("is-error");
  }

  function createSvg(paths) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    paths.forEach(([tag, attrs]) => {
      const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      svg.appendChild(el);
    });
    return svg;
  }

  function createPlaceholder(title, description, iconPaths) {
    const wrap = document.createElement("div");
    wrap.className = "pane-placeholder";
    wrap.appendChild(createSvg(iconPaths));
    const h4 = document.createElement("h4");
    h4.textContent = title;
    const p = document.createElement("p");
    p.textContent = description;
    wrap.appendChild(h4);
    wrap.appendChild(p);
    return wrap;
  }

  function renderMessageSkeletons(count = 6) {
    const stack = document.createElement("div");
    stack.className = "skeleton-stack";
    for (let i = 0; i < count; i += 1) {
      const card = document.createElement("div");
      card.className = "skeleton-card";
      const av = document.createElement("div");
      av.className = "skeleton skeleton-avatar";
      const lines = document.createElement("div");
      lines.className = "skeleton-lines";
      ["w-40", "w-85", "w-60"].forEach((w) => {
        const line = document.createElement("div");
        line.className = `skeleton skeleton-line ${w}`;
        lines.appendChild(line);
      });
      card.appendChild(av);
      card.appendChild(lines);
      stack.appendChild(card);
    }
    els.messageList.replaceChildren(stack);
  }

  /* ---------- Left Column: Accounts ---------- */
  function filterAccounts() {
    const q = state.accountQuery.trim().toLowerCase();
    els.accountSearchClear.hidden = q.length === 0;
    if (!q) {
      state.filteredAccounts = state.accounts.slice();
    } else {
      state.filteredAccounts = state.accounts.filter((acc) => {
        const lineTag = `#${acc.line}`;
        return acc.address.toLowerCase().includes(q) || lineTag.includes(q);
      });
    }
    const total = state.accounts.length;
    const shown = state.filteredAccounts.length;
    els.accountCountBadge.textContent = `${total} tài khoản`;
    els.accountFilterMeta.textContent = q
      ? `Tìm thấy ${shown} / ${total} email`
      : `Tất cả ${total} email`;
    renderAccounts();
  }

  function renderAccounts() {
    if (state.loadingAccounts) {
      renderAccountSkeletons();
      return;
    }
    if (!state.accounts.length) {
      els.accountList.replaceChildren(
        createPlaceholder(
          "Chưa có tài khoản",
          "Kiểm tra file tk.txt rồi bấm nút nạp lại ở góc trên.",
          [
            ["rect", { x: "3", y: "5", width: "18", height: "14", rx: "2" }],
            ["path", { d: "m3 7 9 6 9-6" }],
          ]
        )
      );
      return;
    }
    if (!state.filteredAccounts.length) {
      els.accountList.replaceChildren(
        createPlaceholder(
          "Không tìm thấy email phù hợp",
          `Không có email nào khớp với "${state.accountQuery}".`,
          [
            ["circle", { cx: "11", cy: "11", r: "8" }],
            ["path", { d: "m21 21-4.3-4.3" }],
          ]
        )
      );
      return;
    }

    const frag = document.createDocumentFragment();
    state.filteredAccounts.forEach((acc) => {
      const btn = document.createElement("div");
      btn.className = "account-card";
      btn.setAttribute("role", "option");
      btn.tabIndex = 0;
      const isSelected = acc.index === state.selectedAccountIndex;
      btn.setAttribute("aria-selected", String(isSelected));
      if (isSelected) btn.classList.add("is-selected");

      const avatar = document.createElement("div");
      avatar.className = "avatar";
      avatar.style.background = avatarColor(acc.address);
      avatar.textContent = initialsFrom(acc.address);

      const info = document.createElement("div");
      info.className = "account-info";

      const emailEl = document.createElement("div");
      emailEl.className = "account-email";
      emailEl.textContent = acc.address;
      emailEl.title = acc.address;

      const sub = document.createElement("div");
      sub.className = "account-sub";
      const linePill = document.createElement("span");
      linePill.className = "line-pill";
      linePill.textContent = `#${acc.line}`;
      sub.appendChild(linePill);

      const cached = state.inboxCache.get(acc.index);
      if (cached) {
        const countPill = document.createElement("span");
        countPill.className = "account-count-pill";
        countPill.textContent = `${cached.messages.length} thư`;
        sub.appendChild(countPill);
      } else {
        const domain = acc.address.split("@")[1] || "";
        const domSpan = document.createElement("span");
        domSpan.textContent = domain;
        sub.appendChild(domSpan);
      }

      info.appendChild(emailEl);
      info.appendChild(sub);

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "account-copy-btn";
      copyBtn.title = "Sao chép email";
      copyBtn.setAttribute("aria-label", `Sao chép ${acc.address}`);
      copyBtn.appendChild(
        createSvg([
          ["rect", { width: "14", height: "14", x: "8", y: "8", rx: "2", ry: "2" }],
          ["path", { d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" }],
        ])
      );
      copyBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        copyText(acc.address, `Đã sao chép ${acc.address}`);
      });

      btn.appendChild(avatar);
      btn.appendChild(info);
      btn.appendChild(copyBtn);

      const activate = () => {
        if (state.mode === "batch") {
          const card = els.batchResults.querySelector(`[data-batch-account="${acc.index}"]`);
          if (card) {
            card.scrollIntoView({ behavior: "smooth", block: "nearest" });
          } else {
            rescanSingleAccount(acc.index);
          }
          return;
        }
        selectAccount(acc.index);
      };
      btn.addEventListener("click", activate);
      btn.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          activate();
        }
      });

      frag.appendChild(btn);
    });
    els.accountList.replaceChildren(frag);
  }

  function renderAccountSkeletons() {
    const stack = document.createElement("div");
    stack.className = "skeleton-stack";
    for (let i = 0; i < 4; i += 1) {
      const card = document.createElement("div");
      card.className = "skeleton-card";
      const av = document.createElement("div");
      av.className = "skeleton skeleton-avatar";
      const lines = document.createElement("div");
      lines.className = "skeleton-lines";
      ["w-85", "w-40"].forEach((w) => {
        const line = document.createElement("div");
        line.className = `skeleton skeleton-line ${w}`;
        lines.appendChild(line);
      });
      card.appendChild(av);
      card.appendChild(lines);
      stack.appendChild(card);
    }
    els.accountList.replaceChildren(stack);
  }

  /* ---------- Middle Column: Messages ---------- */
  function filterMessages() {
    const q = state.messageQuery.trim().toLowerCase();
    els.messageSearchClear.hidden = q.length === 0;
    if (!q) {
      state.filteredMessages = state.messages.slice();
    } else {
      state.filteredMessages = state.messages.filter((m) => {
        return (
          (m.subject || "").toLowerCase().includes(q) ||
          (m.sender || "").toLowerCase().includes(q) ||
          (m.sender_name || "").toLowerCase().includes(q) ||
          (m.sender_email || "").toLowerCase().includes(q) ||
          (m.date || "").toLowerCase().includes(q)
        );
      });
    }

    if (state.selectedAccountIndex === null) {
      els.messageFilterMeta.textContent = "Chưa tải hộp thư";
    } else if (state.loadingInbox) {
      els.messageFilterMeta.textContent = "Đang kết nối IMAP OAuth...";
    } else if (q) {
      els.messageFilterMeta.textContent = `Khớp ${state.filteredMessages.length} / ${state.messages.length} thư`;
    } else {
      els.messageFilterMeta.textContent = `${state.messages.length} thư gần nhất`;
    }
    renderMessages();
  }

  function renderMessages() {
    els.messageErrorBanner.hidden = !state.inboxError;
    if (state.inboxError) {
      els.messageErrorText.textContent = state.inboxError;
    }

    if (state.selectedAccountIndex === null) {
      els.messageList.replaceChildren(
        createPlaceholder(
          "Chọn email ở cột bên trái",
          "Bấm vào một tài khoản email để xem danh sách thư đến tại đây.",
          [
            ["path", { d: "M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" }],
            ["polyline", { points: "22,6 12,13 2,6" }],
          ]
        )
      );
      return;
    }

    if (state.loadingInbox) {
      renderMessageSkeletons();
      return;
    }

    if (state.inboxError && !state.messages.length) {
      els.messageList.replaceChildren();
      return;
    }

    if (!state.messages.length) {
      els.messageList.replaceChildren(
        createPlaceholder(
          "Hộp thư trống",
          "Không có thư nào trong Inbox của tài khoản này.",
          [
            ["polyline", { points: "22 12 16 12 14 15 10 15 8 12 2 12" }],
            ["path", { d: "M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" }],
          ]
        )
      );
      return;
    }

    if (!state.filteredMessages.length) {
      els.messageList.replaceChildren(
        createPlaceholder(
          "Không có thư khớp từ khóa",
          `Không tìm thấy thư chứa "${state.messageQuery}".`,
          [
            ["circle", { cx: "11", cy: "11", r: "8" }],
            ["path", { d: "m21 21-4.3-4.3" }],
          ]
        )
      );
      return;
    }

    const frag = document.createDocumentFragment();
    state.filteredMessages.forEach((msg) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "message-card";
      card.setAttribute("role", "option");
      const isSelected = msg.uid === state.selectedUid;
      card.setAttribute("aria-selected", String(isSelected));
      if (isSelected) card.classList.add("is-selected");

      const avatar = document.createElement("div");
      avatar.className = "avatar";
      const senderSeed = msg.sender_email || msg.sender_name || msg.sender || "sender";
      avatar.style.background = avatarColor(senderSeed);
      avatar.textContent = initialsFrom(msg.sender_name || msg.sender_email || msg.sender);

      const body = document.createElement("div");
      body.className = "message-card-body";

      const top = document.createElement("div");
      top.className = "message-card-top";
      const senderEl = document.createElement("span");
      senderEl.className = "message-sender";
      senderEl.textContent = msg.sender_name || msg.sender_email || msg.sender || "Không rõ người gửi";
      const timeEl = document.createElement("span");
      timeEl.className = "message-time";
      timeEl.textContent = formatRelativeTime(msg.date_iso, msg.date);
      top.appendChild(senderEl);
      top.appendChild(timeEl);

      const subjectEl = document.createElement("div");
      subjectEl.className = "message-subject";
      subjectEl.textContent = msg.subject || "(Không có tiêu đề)";

      const subEl = document.createElement("div");
      subEl.className = "message-sender-sub";
      subEl.textContent = msg.sender_email || msg.sender || "";

      body.appendChild(top);
      body.appendChild(subjectEl);
      body.appendChild(subEl);

      card.appendChild(avatar);
      card.appendChild(body);
      card.addEventListener("click", () => selectMessage(msg.uid));
      frag.appendChild(card);
    });
    els.messageList.replaceChildren(frag);
  }

  /* ---------- Right Column: Reader ---------- */
  function showReaderEmpty(title, desc) {
    els.readerArticle.hidden = true;
    els.readerEmpty.hidden = false;
    els.readerEmptyTitle.textContent = title;
    els.readerEmptyDesc.textContent = desc;
  }

  function buildSandboxedHtmlDoc(rawHtml) {
    return [
      "<!DOCTYPE html><html><head><meta charset='utf-8'>",
      "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data: https:; font-src data:;\">",
      "<style>",
      "html,body{margin:0;padding:18px 22px;background:#ffffff;color:#0f172a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;font-size:14px;line-height:1.65;word-wrap:break-word;}",
      "img{max-width:100%;height:auto;}",
      "table{max-width:100%!important;}",
      "a{color:#0066ff;}",
      "pre,code{white-space:pre-wrap;word-break:break-word;}",
      "</style></head><body>",
      rawHtml,
      "</body></html>",
    ].join("");
  }

  function renderReaderBody(detail) {
    state.activeDetail = detail || null;
    els.readerSkeleton.hidden = true;
    els.readerErrorBanner.hidden = !state.bodyError;
    if (state.bodyError) {
      els.readerErrorText.textContent = state.bodyError;
      els.readerBodyWrap.hidden = true;
      els.otpBanner.hidden = true;
      els.viewModeToggle.hidden = true;
      return;
    }

    if (!detail) {
      els.readerBodyWrap.hidden = true;
      els.otpBanner.hidden = true;
      els.viewModeToggle.hidden = true;
      return;
    }

    const hasHtml = Boolean(detail.html && detail.html.trim());
    els.viewModeToggle.hidden = !hasHtml;
    if (!hasHtml) {
      state.viewMode = "text";
    }

    els.viewModeToggle.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.mode === state.viewMode);
    });

    const otp = detail.otp || detectOtp(detail.subject, detail.text);
    state.detectedOtp = otp;
    els.otpBanner.hidden = !otp;
    if (otp) {
      els.otpCode.textContent = otp;
    }

    els.readerBodyWrap.hidden = false;
    if (hasHtml && state.viewMode === "html") {
      els.readerHtmlSheet.hidden = false;
      els.readerPlain.hidden = true;
      els.readerHtmlFrame.srcdoc = buildSandboxedHtmlDoc(detail.html);
    } else {
      els.readerHtmlSheet.hidden = true;
      els.readerPlain.hidden = false;
      els.readerPlain.textContent = detail.text || "Thư này không có nội dung văn bản.";
    }
  }

  function renderReaderHeader(summary, detail = null) {
    const activeAcc = state.accounts.find((a) => a.index === state.selectedAccountIndex);
    const data = detail || summary;
    if (!data) {
      showReaderEmpty(
        "Chọn một thư để đọc",
        "Bấm vào bất kỳ thư nào ở cột giữa để xem toàn bộ nội dung tại đây."
      );
      return;
    }

    els.readerEmpty.hidden = true;
    els.readerArticle.hidden = false;

    els.readerSubject.textContent = data.subject || "(Không có tiêu đề)";
    const senderSeed = data.sender_email || data.sender_name || data.sender || "sender";
    els.readerAvatar.style.background = avatarColor(senderSeed);
    els.readerAvatar.textContent = initialsFrom(data.sender_name || data.sender_email || data.sender);
    els.readerSenderName.textContent = data.sender_name || data.sender_email || data.sender || "Không rõ người gửi";
    els.readerSenderEmail.textContent =
      data.sender_email && data.sender_email !== data.sender_name ? `<${data.sender_email}>` : "";
    els.readerTo.textContent = (detail && detail.to) || (activeAcc ? activeAcc.address : "—");
    els.readerDate.textContent = formatFullDate(data.date_iso, data.date);
  }

  /* ---------- Batch Mode & OTP Scanner ---------- */
  function setMode(nextMode) {
    const mode = nextMode === "batch" ? "batch" : "inbox";
    state.mode = mode;

    els.modeSwitcher.querySelectorAll(".mode-btn").forEach((btn) => {
      const active = btn.dataset.mode === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    const isBatch = mode === "batch";
    els.shell.classList.toggle("is-batch-mode", isBatch);
    els.messagePane.hidden = isBatch;
    els.batchPane.hidden = !isBatch;

    if (isBatch) {
      renderBatchResults();
      if (!state.activeDetail) {
        showReaderEmpty(
          "Quét hàng loạt theo người gửi",
          "Nhập địa chỉ người gửi (VD: notification@email.meta.com) rồi bấm Quét hàng loạt để lọc thư chưa đọc và trích xuất mã OTP của từng tài khoản."
        );
      }
    } else if (!state.selectedUid) {
      showReaderEmpty(
        "Chọn một email để bắt đầu",
        "Bấm vào tài khoản ở cột bên trái để tải danh sách thư ở giữa, sau đó bấm vào từng thư để xem nội dung chi tiết tại đây."
      );
    }
  }

  function stopBatchScan() {
    state.batchRunId += 1;
    state.batchRunning = false;
    state.batchAbortControllers.forEach((c) => c.abort());
    state.batchAbortControllers.clear();
    updateBatchStartButton();
    setStatus("Đã dừng quét hàng loạt", "ok");
  }

  function updateBatchStartButton() {
    const btn = els.batchStartBtn;
    btn.classList.toggle("is-running", state.batchRunning);
    const label = btn.querySelector("span");
    if (label) {
      label.textContent = state.batchRunning ? "Dừng quét" : "Quét hàng loạt";
    }
  }

  function getBatchParams() {
    return {
      sender: els.batchSenderInput.value.trim(),
      unreadOnly: els.batchUnreadOnly.checked,
      limit: Number(els.batchLimitSelect.value) || 10,
      scope: els.batchScopeSelect.value === "filtered" ? "filtered" : "all",
    };
  }

  function updateBatchSummary() {
    const entries = Array.from(state.batchResults.values());
    if (!entries.length) {
      els.batchSummaryBar.hidden = true;
      els.batchCopyAllBtn.disabled = true;
      return;
    }

    els.batchSummaryBar.hidden = false;
    const total = state.batchTotalTargets || entries.length;
    let scanned = 0;
    let totalMails = 0;
    let totalOtps = 0;
    let totalErrors = 0;

    entries.forEach((item) => {
      if (item.status === "done" || item.status === "error") {
        scanned += 1;
      }
      if (item.status === "done" && item.data) {
        const msgs = item.data.messages || [];
        totalMails += msgs.length;
        msgs.forEach((m) => {
          if (m.otp) totalOtps += 1;
        });
      }
      if (item.status === "error") {
        totalErrors += 1;
      }
    });

    const pct = total > 0 ? Math.round((scanned / total) * 100) : 0;
    els.batchProgressBar.style.width = `${pct}%`;
    els.batchKpiScanned.textContent = `${scanned}/${total}`;
    els.batchKpiMails.textContent = String(totalMails);
    els.batchKpiOtps.textContent = String(totalOtps);
    els.batchKpiErrors.textContent = String(totalErrors);
    els.batchKpiErrorsWrap.hidden = totalErrors === 0;
    els.batchCopyAllBtn.disabled = totalOtps === 0;
  }

  function openBatchMessage(account, msg) {
    state.selectedAccountIndex = account.index;
    state.selectedBatchMailKey = `${account.index}:${msg.uid}`;
    renderAccounts();
    renderBatchResults();

    const detail = {
      ...msg,
      to: msg.to || account.address,
    };
    state.viewMode = detail.html && detail.html.trim() ? "html" : "text";
    renderReaderHeader(detail, detail);
    renderReaderBody(detail);
    setStatus(`Đang xem thư của ${account.address}`, "ok");
  }

  function createOtpChip(otp, labelSuffix = "") {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "otp-chip";
    chip.title = `Bấm để sao chép OTP ${otp}`;
    chip.appendChild(
      createSvg([
        ["rect", { width: "14", height: "14", x: "8", y: "8", rx: "2", ry: "2" }],
        ["path", { d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" }],
      ])
    );
    const codeText = document.createElement("span");
    codeText.textContent = labelSuffix ? `${labelSuffix} ${otp}` : otp;
    chip.appendChild(codeText);
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      copyText(otp, `Đã sao chép OTP ${otp}`);
    });
    return chip;
  }

  function renderBatchResults() {
    updateBatchSummary();
    const entries = Array.from(state.batchResults.values());

    if (!entries.length) {
      els.batchResults.replaceChildren(
        createPlaceholder(
          "Sẵn sàng quét hàng loạt",
          "Chọn người gửi (VD: notification@email.meta.com) hoặc để trống để quét toàn bộ thư chưa đọc từ tất cả tài khoản.",
          [
            ["polygon", { points: "13 2 3 14 12 14 11 22 21 10 12 10 13 2" }],
          ]
        )
      );
      return;
    }

    const filtered = entries.filter((entry) => {
      if (state.batchFilter === "with-mails") {
        return entry.status === "done" && entry.data && entry.data.messages.length > 0;
      }
      if (state.batchFilter === "with-otp") {
        return entry.status === "done" && entry.data && Boolean(entry.data.latest_otp);
      }
      if (state.batchFilter === "errors") {
        return entry.status === "error";
      }
      return true;
    });

    if (!filtered.length) {
      els.batchResults.replaceChildren(
        createPlaceholder(
          "Không có tài khoản khớp bộ lọc",
          "Thử chuyển bộ lọc phía trên về \"Tất cả\" để xem toàn bộ kết quả quét.",
          [
            ["circle", { cx: "11", cy: "11", r: "8" }],
            ["path", { d: "m21 21-4.3-4.3" }],
          ]
        )
      );
      return;
    }

    const frag = document.createDocumentFragment();
    filtered.forEach((entry) => {
      const { account, status, data, error } = entry;
      const messages = (data && data.messages) || [];
      const hasBodyRows = status === "error" || (status === "done" && messages.length >= 0);

      const card = document.createElement("div");
      card.className = "batch-account-card";
      card.dataset.batchAccount = String(account.index);
      if (!hasBodyRows) card.classList.add("is-collapsed");

      const header = document.createElement("div");
      header.className = "batch-account-header";

      const left = document.createElement("div");
      left.className = "batch-acc-left";

      const av = document.createElement("div");
      av.className = "avatar";
      av.style.background = avatarColor(account.address);
      av.textContent = initialsFrom(account.address);

      const meta = document.createElement("div");
      meta.className = "batch-acc-meta";

      const emailEl = document.createElement("div");
      emailEl.className = "batch-acc-email";
      emailEl.textContent = account.address;
      emailEl.title = account.address;

      const sub = document.createElement("div");
      sub.className = "batch-acc-sub";
      const linePill = document.createElement("span");
      linePill.className = "line-pill";
      linePill.textContent = `#${account.line}`;
      sub.appendChild(linePill);

      const badge = document.createElement("span");
      badge.className = "status-badge";
      if (status === "pending") {
        badge.textContent = "Đang chờ";
      } else if (status === "scanning") {
        badge.classList.add("is-scanning");
        badge.textContent = "Đang quét...";
      } else if (status === "error") {
        badge.classList.add("is-error");
        badge.textContent = "Lỗi";
      } else if (messages.length > 0) {
        badge.classList.add("is-done");
        badge.textContent = `${messages.length} thư khớp`;
      } else {
        badge.textContent = "0 thư khớp";
      }
      sub.appendChild(badge);

      meta.appendChild(emailEl);
      meta.appendChild(sub);
      left.appendChild(av);
      left.appendChild(meta);

      const right = document.createElement("div");
      right.className = "batch-acc-right";

      if (status === "done" && data && data.latest_otp) {
        right.appendChild(createOtpChip(data.latest_otp, "OTP:"));
      }

      const copyEmailBtn = document.createElement("button");
      copyEmailBtn.type = "button";
      copyEmailBtn.className = "icon-btn icon-btn-sm";
      copyEmailBtn.title = "Sao chép email";
      copyEmailBtn.setAttribute("aria-label", `Sao chép ${account.address}`);
      copyEmailBtn.appendChild(
        createSvg([
          ["rect", { width: "14", height: "14", x: "8", y: "8", rx: "2", ry: "2" }],
          ["path", { d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" }],
        ])
      );
      copyEmailBtn.addEventListener("click", () => copyText(account.address, `Đã sao chép ${account.address}`));
      right.appendChild(copyEmailBtn);

      const rescanBtn = document.createElement("button");
      rescanBtn.type = "button";
      rescanBtn.className = "icon-btn icon-btn-sm";
      rescanBtn.title = "Quét lại tài khoản này";
      rescanBtn.setAttribute("aria-label", `Quét lại ${account.address}`);
      if (status === "scanning") rescanBtn.classList.add("is-spinning");
      rescanBtn.disabled = status === "scanning";
      rescanBtn.appendChild(
        createSvg([
          ["path", { d: "M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }],
          ["path", { d: "M3 3v5h5" }],
          ["path", { d: "M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16" }],
          ["path", { d: "M16 16h5v5" }],
        ])
      );
      rescanBtn.addEventListener("click", () => rescanSingleAccount(account.index));
      right.appendChild(rescanBtn);

      header.appendChild(left);
      header.appendChild(right);
      card.appendChild(header);

      if (status === "error") {
        const errDiv = document.createElement("div");
        errDiv.className = "batch-account-msg is-error";
        errDiv.textContent = error || "Không thể kết nối IMAP cho tài khoản này.";
        card.appendChild(errDiv);
      } else if (status === "done" && messages.length === 0) {
        const emptyDiv = document.createElement("div");
        emptyDiv.className = "batch-account-msg";
        emptyDiv.textContent = data && data.unread_only
          ? "Không có thư chưa đọc khớp điều kiện."
          : "Không có thư khớp điều kiện.";
        card.appendChild(emptyDiv);
      } else if (status === "done" && messages.length > 0) {
        const list = document.createElement("div");
        list.className = "batch-mail-list";

        messages.forEach((msg) => {
          const row = document.createElement("button");
          row.type = "button";
          row.className = "batch-mail-row";
          const rowKey = `${account.index}:${msg.uid}`;
          if (state.selectedBatchMailKey === rowKey) {
            row.classList.add("is-selected");
          }

          const main = document.createElement("div");
          main.className = "batch-mail-main";

          const top = document.createElement("div");
          top.className = "batch-mail-top";
          if (msg.is_unread) {
            const dot = document.createElement("span");
            dot.className = "unread-dot";
            dot.title = "Thư chưa đọc";
            top.appendChild(dot);
          }
          const subj = document.createElement("span");
          subj.className = "batch-mail-subject";
          subj.textContent = msg.subject || "(Không có tiêu đề)";
          top.appendChild(subj);

          const mailMeta = document.createElement("div");
          mailMeta.className = "batch-mail-meta";
          const senderEl = document.createElement("span");
          senderEl.className = "batch-mail-sender";
          senderEl.textContent = msg.sender_email
            ? `${msg.sender_name || msg.sender_email} <${msg.sender_email}>`
            : (msg.sender || "Không rõ người gửi");
          mailMeta.appendChild(senderEl);

          main.appendChild(top);
          main.appendChild(mailMeta);

          if (msg.snippet) {
            const snip = document.createElement("div");
            snip.className = "batch-mail-snippet";
            snip.textContent = msg.snippet;
            main.appendChild(snip);
          }

          const side = document.createElement("div");
          side.className = "batch-mail-side";
          const timeEl = document.createElement("span");
          timeEl.className = "message-time";
          timeEl.textContent = formatRelativeTime(msg.date_iso, msg.date);
          side.appendChild(timeEl);

          if (msg.otp) {
            side.appendChild(createOtpChip(msg.otp));
          }

          row.appendChild(main);
          row.appendChild(side);
          row.addEventListener("click", () => openBatchMessage(account, msg));
          list.appendChild(row);
        });

        card.appendChild(list);
      }

      frag.appendChild(card);
    });

    els.batchResults.replaceChildren(frag);
  }

  async function scanOneAccount(account, params, runId) {
    const controller = new AbortController();
    state.batchAbortControllers.add(controller);

    state.batchResults.set(account.index, {
      account,
      status: "scanning",
      data: null,
      error: null,
    });
    renderBatchResults();

    try {
      const qs = new URLSearchParams({
        sender: params.sender,
        unread_only: params.unreadOnly ? "1" : "0",
        limit: String(params.limit),
      });
      const data = await fetchJson(
        `/api/accounts/${encodeURIComponent(account.index)}/scan?${qs.toString()}`,
        { signal: controller.signal }
      );
      if (runId !== state.batchRunId) return;
      state.batchResults.set(account.index, {
        account,
        status: "done",
        data,
        error: null,
      });
    } catch (err) {
      if (err.name === "AbortError" || runId !== state.batchRunId) return;
      state.batchResults.set(account.index, {
        account,
        status: "error",
        data: null,
        error: err.message || "Lỗi quét hộp thư.",
      });
    } finally {
      state.batchAbortControllers.delete(controller);
      if (runId === state.batchRunId) {
        renderBatchResults();
      }
    }
  }

  async function startBatchScan() {
    if (state.batchRunning) {
      stopBatchScan();
      return;
    }
    const params = getBatchParams();
    const targets = params.scope === "filtered"
      ? state.filteredAccounts.slice()
      : state.accounts.slice();

    if (!targets.length) {
      showToast("Không có tài khoản nào trong phạm vi quét.");
      return;
    }

    const runId = ++state.batchRunId;
    state.batchRunning = true;
    state.batchTotalTargets = targets.length;
    state.batchResults.clear();
    targets.forEach((acc) => {
      state.batchResults.set(acc.index, {
        account: acc,
        status: "pending",
        data: null,
        error: null,
      });
    });

    updateBatchStartButton();
    setStatus(`Đang quét ${targets.length} tài khoản...`, "loading");
    renderBatchResults();

    let cursor = 0;
    const workerCount = Math.min(2, targets.length);
    const workers = Array.from({ length: workerCount }, async () => {
      while (runId === state.batchRunId) {
        const idx = cursor;
        cursor += 1;
        if (idx >= targets.length) break;
        await scanOneAccount(targets[idx], params, runId);
      }
    });

    await Promise.all(workers);

    if (runId === state.batchRunId) {
      state.batchRunning = false;
      updateBatchStartButton();
      renderBatchResults();
      setStatus(`Đã quét xong ${targets.length} tài khoản`, "ok");
    }
  }

  async function rescanSingleAccount(index) {
    const acc = state.accounts.find((a) => a.index === index);
    if (!acc) return;
    const params = getBatchParams();
    if (!state.batchResults.has(index)) {
      state.batchTotalTargets = Math.max(state.batchTotalTargets, state.batchResults.size + 1);
    }
    const runId = state.batchRunId;
    setStatus(`Đang quét lại ${acc.address}...`, "loading");
    await scanOneAccount(acc, params, runId);
    if (runId === state.batchRunId && !state.batchRunning) {
      setStatus(`Đã quét xong ${acc.address}`, "ok");
    }
  }

  function copyAllOtps() {
    const lines = [];
    state.batchResults.forEach((entry) => {
      if (entry.status !== "done" || !entry.data) return;
      (entry.data.messages || []).forEach((msg) => {
        if (msg.otp) {
          lines.push(`${entry.account.address} | ${msg.otp} | ${msg.subject}`);
        }
      });
    });
    if (!lines.length) {
      showToast("Chưa tìm thấy mã OTP nào.");
      return;
    }
    copyText(lines.join("\n"), `Đã sao chép ${lines.length} mã OTP`);
  }

  /* ---------- API Actions ---------- */
  async function fetchJson(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.headers || {}),
      },
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.error || `Lỗi máy chủ (${response.status})`);
    }
    return payload;
  }

  async function loadAccounts(reloadFile = false) {
    state.loadingAccounts = true;
    setStatus(reloadFile ? "Đang nạp lại tk.txt..." : "Đang tải danh sách tài khoản...", "loading");
    els.reloadAccountsBtn.classList.add("is-spinning");
    renderAccounts();

    try {
      const data = await fetchJson(
        reloadFile ? "/api/accounts/reload" : "/api/accounts",
        reloadFile ? { method: "POST" } : {}
      );
      state.accounts = data.accounts || [];
      if (reloadFile) {
        stopBatchScan();
        state.batchResults.clear();
        state.batchTotalTargets = 0;
        state.selectedBatchMailKey = null;
        state.activeDetail = null;
        state.inboxCache.clear();
        state.messageCache.clear();
        state.selectedAccountIndex = null;
        state.messages = [];
        state.filteredMessages = [];
        state.selectedUid = null;
        state.currentVersion = null;
        state.inboxError = null;
        state.bodyError = null;
        els.activeAccountTitle.textContent = "Chưa chọn email";
        els.activeAccountSub.textContent = "Chọn một email ở cột bên trái để đọc hộp thư";
        els.copyActiveEmailBtn.hidden = true;
        els.refreshInboxBtn.disabled = true;
        showReaderEmpty(
          "Chọn một email để bắt đầu",
          "Bấm vào tài khoản ở cột bên trái để tải danh sách thư ở giữa."
        );
      }
      setStatus(`Đã nạp ${state.accounts.length} tài khoản từ tk.txt`, "ok");
    } catch (error) {
      state.accounts = [];
      setStatus(error.message || "Không đọc được tk.txt", "error");
      showToast(error.message || "Không đọc được tk.txt");
    } finally {
      state.loadingAccounts = false;
      els.reloadAccountsBtn.classList.remove("is-spinning");
      filterAccounts();
      filterMessages();
      if (state.mode === "batch") {
        renderBatchResults();
      }
    }
  }

  async function selectAccount(index, { forceRefresh = false } = {}) {
    const account = state.accounts.find((a) => a.index === index);
    if (!account) return;

    state.selectedAccountIndex = index;
    state.selectedUid = null;
    state.activeDetail = null;
    state.bodyError = null;
    state.inboxError = null;
    state.messageQuery = "";
    els.messageSearch.value = "";

    els.activeAccountTitle.textContent = account.address;
    els.activeAccountSub.textContent = `Tài khoản dòng #${account.line} trong tk.txt`;
    els.copyActiveEmailBtn.hidden = false;
    els.refreshInboxBtn.disabled = false;

    renderAccounts();
    showReaderEmpty(
      "Chọn một thư để đọc",
      `Đang xem hộp thư của ${account.address}. Bấm vào một thư ở cột giữa để hiển thị nội dung.`
    );

    const cached = state.inboxCache.get(index);
    if (cached && !forceRefresh && cached.loadedLimit === state.limit) {
      state.currentVersion = cached.version;
      state.messages = cached.messages;
      state.loadingInbox = false;
      setStatus(`Đã hiển thị ${cached.messages.length} thư (bộ nhớ đệm)`, "ok");
      filterMessages();
      return;
    }

    if (state.inboxAbort) state.inboxAbort.abort();
    if (state.bodyAbort) state.bodyAbort.abort();
    const controller = new AbortController();
    state.inboxAbort = controller;
    const reqId = ++state.inboxReqId;

    state.loadingInbox = true;
    state.messages = [];
    els.refreshInboxBtn.classList.add("is-spinning");
    setStatus(`Đang tải Inbox của ${account.address}...`, "loading");
    filterMessages();

    try {
      const data = await fetchJson(
        `/api/accounts/${encodeURIComponent(index)}/messages?limit=${encodeURIComponent(state.limit)}`,
        { signal: controller.signal }
      );
      if (reqId !== state.inboxReqId) return;

      state.currentVersion = data.version;
      state.messages = data.messages || [];
      state.inboxCache.set(index, {
        version: data.version,
        messages: state.messages,
        loadedLimit: state.limit,
      });
      setStatus(
        state.messages.length
          ? `Đã tải ${state.messages.length} thư cho ${account.address}`
          : `Hộp thư ${account.address} trống`,
        "ok"
      );
      renderAccounts();
    } catch (error) {
      if (error.name === "AbortError" || reqId !== state.inboxReqId) return;
      state.inboxError = error.message || "Không tải được danh sách thư.";
      setStatus(state.inboxError, "error");
    } finally {
      if (reqId === state.inboxReqId) {
        state.loadingInbox = false;
        els.refreshInboxBtn.classList.remove("is-spinning");
        filterMessages();
      }
    }
  }

  async function selectMessage(uid, { forceRefresh = false } = {}) {
    if (state.selectedAccountIndex === null) return;
    const summary = state.messages.find((m) => m.uid === uid);
    if (!summary) return;

    state.selectedUid = uid;
    state.bodyError = null;
    renderMessages();
    renderReaderHeader(summary);

    const cacheKey = `${state.selectedAccountIndex}:${state.currentVersion}:${uid}`;
    const cachedDetail = state.messageCache.get(cacheKey);
    if (cachedDetail && !forceRefresh) {
      state.viewMode = cachedDetail.html && cachedDetail.html.trim() ? "html" : "text";
      renderReaderHeader(summary, cachedDetail);
      renderReaderBody(cachedDetail);
      setStatus("Đã mở nội dung thư", "ok");
      return;
    }

    if (state.bodyAbort) state.bodyAbort.abort();
    const controller = new AbortController();
    state.bodyAbort = controller;
    const reqId = ++state.bodyReqId;

    state.loadingBody = true;
    els.readerErrorBanner.hidden = true;
    els.readerBodyWrap.hidden = true;
    els.otpBanner.hidden = true;
    els.viewModeToggle.hidden = true;
    els.readerSkeleton.hidden = false;
    setStatus("Đang tải nội dung thư...", "loading");

    try {
      const detail = await fetchJson(
        `/api/accounts/${encodeURIComponent(state.selectedAccountIndex)}/messages/${encodeURIComponent(uid)}?version=${encodeURIComponent(state.currentVersion || "")}`,
        { signal: controller.signal }
      );
      if (reqId !== state.bodyReqId) return;

      state.messageCache.set(cacheKey, detail);
      state.viewMode = detail.html && detail.html.trim() ? "html" : "text";
      renderReaderHeader(summary, detail);
      renderReaderBody(detail);
      setStatus("Đã tải nội dung thư", "ok");
    } catch (error) {
      if (error.name === "AbortError" || reqId !== state.bodyReqId) return;
      state.bodyError = error.message || "Không đọc được nội dung thư.";
      els.readerSkeleton.hidden = true;
      renderReaderBody(null);
      setStatus(state.bodyError, "error");
    } finally {
      if (reqId === state.bodyReqId) {
        state.loadingBody = false;
      }
    }
  }

  /* ---------- Theme & Column Resizers ---------- */
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(STORAGE_KEYS.theme, theme);
  }

  function initTheme() {
    const saved = localStorage.getItem(STORAGE_KEYS.theme);
    if (saved === "dark" || saved === "light") {
      applyTheme(saved);
    } else {
      const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
      applyTheme(prefersDark ? "dark" : "light");
    }
  }

  function initResizers() {
    const savedSidebar = Number(localStorage.getItem(STORAGE_KEYS.sidebarWidth));
    const savedList = Number(localStorage.getItem(STORAGE_KEYS.listWidth));
    const savedBatch = Number(localStorage.getItem(STORAGE_KEYS.batchWidth));
    if (savedSidebar >= 220 && savedSidebar <= 440) {
      document.documentElement.style.setProperty("--sidebar-width", `${savedSidebar}px`);
    }
    if (savedList >= 260 && savedList <= 560) {
      document.documentElement.style.setProperty("--list-width", `${savedList}px`);
    }
    if (savedBatch >= 360 && savedBatch <= 760) {
      document.documentElement.style.setProperty("--batch-width", `${savedBatch}px`);
    }

    document.querySelectorAll(".resizer").forEach((handle) => {
      handle.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        const target = handle.dataset.resize;
        handle.classList.add("is-dragging");
        handle.setPointerCapture(e.pointerId);

        const onMove = (moveEvent) => {
          const rect = els.shell.getBoundingClientRect();
          if (target === "left") {
            const width = Math.min(440, Math.max(220, moveEvent.clientX - rect.left));
            document.documentElement.style.setProperty("--sidebar-width", `${Math.round(width)}px`);
            localStorage.setItem(STORAGE_KEYS.sidebarWidth, String(Math.round(width)));
          } else {
            const sidebarW = parseFloat(
              getComputedStyle(document.documentElement).getPropertyValue("--sidebar-width")
            );
            if (state.mode === "batch") {
              const width = Math.min(760, Math.max(360, moveEvent.clientX - rect.left - sidebarW - 5));
              document.documentElement.style.setProperty("--batch-width", `${Math.round(width)}px`);
              localStorage.setItem(STORAGE_KEYS.batchWidth, String(Math.round(width)));
            } else {
              const width = Math.min(560, Math.max(260, moveEvent.clientX - rect.left - sidebarW - 5));
              document.documentElement.style.setProperty("--list-width", `${Math.round(width)}px`);
              localStorage.setItem(STORAGE_KEYS.listWidth, String(Math.round(width)));
            }
          }
        };

        const onUp = () => {
          handle.classList.remove("is-dragging");
          handle.removeEventListener("pointermove", onMove);
          handle.removeEventListener("pointerup", onUp);
          handle.removeEventListener("pointercancel", onUp);
        };

        handle.addEventListener("pointermove", onMove);
        handle.addEventListener("pointerup", onUp);
        handle.addEventListener("pointercancel", onUp);
      });
    });
  }

  /* ---------- Event Wiring ---------- */
  function initEvents() {
    els.themeToggle.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      applyTheme(current === "dark" ? "light" : "dark");
    });

    els.reloadAccountsBtn.addEventListener("click", () => loadAccounts(true));

    els.accountSearch.addEventListener("input", () => {
      state.accountQuery = els.accountSearch.value;
      filterAccounts();
    });
    els.accountSearchClear.addEventListener("click", () => {
      state.accountQuery = "";
      els.accountSearch.value = "";
      filterAccounts();
      els.accountSearch.focus();
    });

    els.messageSearch.addEventListener("input", () => {
      state.messageQuery = els.messageSearch.value;
      filterMessages();
    });
    els.messageSearchClear.addEventListener("click", () => {
      state.messageQuery = "";
      els.messageSearch.value = "";
      filterMessages();
      els.messageSearch.focus();
    });

    els.limitSelect.addEventListener("change", () => {
      state.limit = Number(els.limitSelect.value) || 10;
      if (state.selectedAccountIndex !== null) {
        selectAccount(state.selectedAccountIndex, { forceRefresh: true });
      }
    });

    els.refreshInboxBtn.addEventListener("click", () => {
      if (state.selectedAccountIndex !== null) {
        selectAccount(state.selectedAccountIndex, { forceRefresh: true });
      }
    });

    els.messageRetryBtn.addEventListener("click", () => {
      if (state.selectedAccountIndex !== null) {
        selectAccount(state.selectedAccountIndex, { forceRefresh: true });
      }
    });

    els.readerRetryBtn.addEventListener("click", () => {
      if (state.selectedUid) {
        selectMessage(state.selectedUid, { forceRefresh: true });
      }
    });

    els.copyActiveEmailBtn.addEventListener("click", () => {
      const activeAcc = state.accounts.find((a) => a.index === state.selectedAccountIndex);
      if (activeAcc) copyText(activeAcc.address, `Đã sao chép ${activeAcc.address}`);
    });

    els.copyOtpBtn.addEventListener("click", () => {
      if (state.detectedOtp) copyText(state.detectedOtp, `Đã sao chép mã ${state.detectedOtp}`);
    });

    els.copyBodyBtn.addEventListener("click", () => {
      const key = `${state.selectedAccountIndex}:${state.currentVersion}:${state.selectedUid}`;
      const detail = state.activeDetail || state.messageCache.get(key);
      if (detail) {
        copyText(detail.text || "", "Đã sao chép nội dung thư");
      }
    });

    els.viewModeToggle.addEventListener("click", (e) => {
      const btn = e.target.closest(".seg-btn");
      if (!btn) return;
      state.viewMode = btn.dataset.mode === "text" ? "text" : "html";
      const key = `${state.selectedAccountIndex}:${state.currentVersion}:${state.selectedUid}`;
      const detail = state.activeDetail || state.messageCache.get(key);
      if (detail) renderReaderBody(detail);
    });

    // Batch mode controls
    els.modeSwitcher.addEventListener("click", (e) => {
      const btn = e.target.closest(".mode-btn");
      if (!btn) return;
      setMode(btn.dataset.mode);
    });

    els.batchSenderInput.addEventListener("input", () => {
      els.batchSenderClear.hidden = els.batchSenderInput.value.length === 0;
    });

    els.batchSenderClear.addEventListener("click", () => {
      els.batchSenderInput.value = "";
      els.batchSenderClear.hidden = true;
      els.batchSenderInput.focus();
    });

    els.batchSenderInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        if (!state.batchRunning) startBatchScan();
      }
    });

    els.batchPane.querySelectorAll(".preset-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        els.batchSenderInput.value = chip.dataset.sender || "";
        els.batchSenderClear.hidden = els.batchSenderInput.value.length === 0;
        els.batchSenderInput.focus();
      });
    });

    els.batchStartBtn.addEventListener("click", startBatchScan);
    els.batchCopyAllBtn.addEventListener("click", copyAllOtps);

    els.batchFilterBar.addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-pill");
      if (!btn) return;
      state.batchFilter = btn.dataset.filter || "all";
      els.batchFilterBar.querySelectorAll(".filter-pill").forEach((pill) => {
        pill.classList.toggle("is-active", pill.dataset.filter === state.batchFilter);
      });
      renderBatchResults();
    });

    // Global keyboard navigation
    document.addEventListener("keydown", (e) => {
      const activeTag = (document.activeElement && document.activeElement.tagName) || "";
      const isTyping = activeTag === "INPUT" || activeTag === "TEXTAREA" || activeTag === "SELECT";

      if (e.key === "Escape") {
        if (document.activeElement === els.accountSearch && els.accountSearch.value) {
          state.accountQuery = "";
          els.accountSearch.value = "";
          filterAccounts();
          return;
        }
        if (document.activeElement === els.messageSearch && els.messageSearch.value) {
          state.messageQuery = "";
          els.messageSearch.value = "";
          filterMessages();
          return;
        }
      }

      if (isTyping) return;

      if (e.key === "/") {
        e.preventDefault();
        els.accountSearch.focus();
        els.accountSearch.select();
      } else if ((e.key === "r" || e.key === "R") && !e.ctrlKey && !e.metaKey) {
        if (state.selectedAccountIndex !== null) {
          e.preventDefault();
          selectAccount(state.selectedAccountIndex, { forceRefresh: true });
        }
      } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && state.filteredMessages.length) {
        e.preventDefault();
        const idx = state.filteredMessages.findIndex((m) => m.uid === state.selectedUid);
        const delta = e.key === "ArrowDown" ? 1 : -1;
        const nextIdx =
          idx === -1
            ? 0
            : Math.min(state.filteredMessages.length - 1, Math.max(0, idx + delta));
        const nextMsg = state.filteredMessages[nextIdx];
        if (nextMsg && nextMsg.uid !== state.selectedUid) {
          selectMessage(nextMsg.uid);
        }
      }
    });
  }

  initTheme();
  initResizers();
  initEvents();
  loadAccounts(false);
})();
