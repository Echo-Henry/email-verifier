// 模式四：命名格式配置模块（支持单域名 vs 所有邮箱通用 domain='null' + 手写自定义模板 + 管理员密码校验）
(() => {
  if (window.__LP_MODE4_PATTERNS_LOADED__) return;
  window.__LP_MODE4_PATTERNS_LOADED__ = true;

  let scopeMode = "global"; // "global" -> domain='null' 通用 | "single" -> 指定单域名

  function getAuthHeaders(extra = {}) {
    const token =
      (typeof accessToken !== "undefined" && accessToken) ||
      localStorage.getItem("lp_access_token") ||
      localStorage.getItem("access_token") ||
      sessionStorage.getItem("access_token") ||
      "";
    return token ? Object.assign({ "X-Access-Token": token }, extra) : extra;
  }

  function expandWildcardLocal(expr) {
    const first = "david", last = "chan", f = "d", l = "c";
    const fillVars = (s) =>
      s
        .replace(/\{first\}/g, first)
        .replace(/\{last\}/g, last)
        .replace(/\{f\}/g, f)
        .replace(/\{l\}/g, l);

    if (!expr.includes("*")) {
      return [fillVars(expr)];
    }
    const seps = [".", "", "_", "-"];
    let variants = [expr];
    while (variants.some((v) => v.includes("*"))) {
      const next = [];
      for (const v of variants) {
        if (!v.includes("*")) {
          if (!next.includes(v)) next.push(v);
          continue;
        }
        for (const sep of seps) {
          const replaced = v.replace("*", sep);
          if (!next.includes(replaced)) next.push(replaced);
        }
      }
      variants = next;
    }
    return variants.map(fillVars);
  }

  function renderSamplePreview(patRaw) {
    const raw = (patRaw || "").trim().toLowerCase();
    const dom = "example.com";
    const presetMap = {
      "first.last": `david.chan@${dom}`,
      "first_last": `david_chan@${dom}`,
      "first-last": `david-chan@${dom}`,
      "firstlast": `davidchan@${dom}`,
      "f.last": `d.chan@${dom}`,
      "f_last": `d_chan@${dom}`,
      "flast": `dchan@${dom}`,
      "first": `david@${dom}`,
      "last.first": `chan.david@${dom}`,
      "lastfirst": `chandavid@${dom}`,
    };
    if (presetMap[raw]) return presetMap[raw];
    if (raw.includes("{") && raw.includes("}")) {
      try {
        const parts = raw.split(",").map((x) => x.trim()).filter(Boolean);
        const emails = [];
        for (const p of parts) {
          for (const loc of expandWildcardLocal(p)) {
            const em = `${loc}@${dom}`;
            if (!emails.includes(em)) emails.push(em);
          }
        }
        if (emails.length) return emails.join(" / ");
      } catch (_) {}
    }
    return `david.chan@${dom}`;
  }

  function applyScopeUI() {
    const domWrap = document.getElementById("m4DomainWrap");
    const btnGlobal = document.getElementById("m4ScopeGlobal");
    const btnSingle = document.getElementById("m4ScopeSingle");
    const hintEl = document.getElementById("m4ScopeHint");
    if (!domWrap || !btnGlobal || !btnSingle) return;

    if (scopeMode === "global") {
      domWrap.classList.add("hidden");
      btnGlobal.className = "px-3 py-1.5 rounded-lg text-xs font-semibold border border-cyan-400 bg-cyan-500/20 text-white transition";
      btnSingle.className = "px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-500 transition";
      if (hintEl) hintEl.textContent = "当前模式：向 domain='null' 的 pattern 字段追加命名格式（逗号分隔）（未匹配到域名时兜底）。";
    } else {
      domWrap.classList.remove("hidden");
      btnSingle.className = "px-3 py-1.5 rounded-lg text-xs font-semibold border border-purple-400 bg-purple-500/20 text-white transition";
      btnGlobal.className = "px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-500 transition";
      if (hintEl) hintEl.textContent = "当前模式：为指定单个企业域名向该域名的 pattern 字段追加命名格式（逗号分隔）。";
    }
  }

  async function refreshCurrentGlobalInfo() {
    const badge = document.getElementById("m4CurrentGlobalBadge");
    if (!badge) return;
    try {
      const res = await fetch("/api/manual-patterns?limit=10", { headers: getAuthHeaders() });
      if (!res.ok) return;
      const d = await res.json();
      const g = d.global_pattern;
      const txt = g && g.pattern ? `当前通用格式 (domain='null')：${g.pattern}` : "当前通用格式 (domain='null')：未设置";
      badge.textContent = txt;
      badge.title = txt;
    } catch (_) {}
  }

  function togglePanel(forceOpen) {
    const panel = document.getElementById("mode4PatternPanel");
    if (!panel) return;
    const willShow = typeof forceOpen === "boolean" ? forceOpen : panel.classList.contains("hidden");
    panel.classList.toggle("hidden", !willShow);
    if (willShow) {
      refreshCurrentGlobalInfo();
    }
  }

  function mountModule() {
    if (document.getElementById("btnOpenMode4Pattern") && document.getElementById("mode4PatternPanel")) {
      return;
    }

    const anchorBtn = Array.from(document.querySelectorAll("button, a")).find(
      (el) => el.textContent && (
        el.textContent.includes("样本库管理") ||
        el.textContent.includes("模式二：邮箱生成") ||
        el.textContent.includes("模式一：邮箱核验")
      )
    );

    if (!document.getElementById("btnOpenMode4Pattern")) {
      const navBtn = document.createElement("button");
      navBtn.id = "btnOpenMode4Pattern";
      navBtn.type = "button";
      navBtn.className = anchorBtn
        ? anchorBtn.className
        : "px-3 py-1.5 rounded-lg text-xs font-semibold border border-cyan-400/60 bg-cyan-500/15 text-cyan-200 hover:bg-cyan-500/25 transition";
      navBtn.textContent = "🧩 命名格式配置";
      navBtn.onclick = () => togglePanel();

      if (anchorBtn && anchorBtn.parentElement) {
        anchorBtn.insertAdjacentElement("afterend", navBtn);
      } else {
        const header = document.querySelector("header") || document.body;
        navBtn.style.position = "fixed";
        navBtn.style.top = "14px";
        navBtn.style.right = "160px";
        navBtn.style.zIndex = "9999";
        header.appendChild(navBtn);
      }
    }

    if (document.getElementById("mode4PatternPanel")) return;

    const savedPwd = sessionStorage.getItem("lp_m4_db_password") || "";

    const panel = document.createElement("section");
    panel.id = "mode4PatternPanel";
    panel.className = "hidden max-w-6xl mx-auto px-4 mt-3 mb-4";
    panel.innerHTML = `
      <div class="rounded-2xl border border-cyan-500/30 bg-slate-950/90 p-5 space-y-4 text-slate-100 shadow-xl">
        <div class="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-800">
          <div class="flex flex-wrap items-center gap-2.5">
            <h3 class="text-sm font-bold text-white">🧩 命名格式直接入库（单域名 / 所有邮箱通用）</h3>
            <span id="m4CurrentGlobalBadge" class="text-xs mono px-2.5 py-1 rounded-xl bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 max-w-xl break-all">当前通用格式 (domain='null')：读取中...</span>
          </div>
          <button id="m4CloseBtn" type="button" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-300">收起</button>
        </div>

        <div class="rounded-xl border border-amber-500/30 bg-amber-950/20 p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div>
            <div class="text-xs font-semibold text-amber-300">🔐 数据库管理员密码（写入鉴权）</div>
            <div class="text-[11px] text-slate-400">输入管理员密码后方可向 domain_patterns 新增命名格式</div>
          </div>
          <div class="flex-1 flex flex-wrap items-center gap-2">
            <input id="m4AdminPwdInput" type="password" value="${savedPwd.replace(/"/g, "&quot;")}"
              placeholder="请输入数据库管理员密码..."
              class="flex-1 min-w-[180px] px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 text-xs text-slate-100 focus:outline-none focus:border-amber-400" />
            <label class="inline-flex items-center gap-1 text-xs text-slate-300 cursor-pointer select-none">
              <input id="m4RememberPwd" type="checkbox" ${savedPwd ? "checked" : ""} class="rounded border-slate-600 bg-slate-800" />
              <span>记住密码</span>
            </label>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex items-center gap-2">
            <button id="m4ScopeGlobal" type="button">🌐 所有邮箱通用 (domain='null')</button>
            <button id="m4ScopeSingle" type="button">🎯 单个域名</button>
          </div>
          <div id="m4ScopeHint" class="text-xs text-slate-400"></div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div id="m4DomainWrap" class="hidden">
            <label class="block text-xs text-slate-400 mb-1">企业域名（单域名模式）</label>
            <input id="m4DomainInput" type="text" placeholder="例如：example.com"
              class="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-cyan-300 mono focus:outline-none focus:border-cyan-400" />
          </div>

          <div>
            <label class="block text-xs text-slate-400 mb-1">快捷预设格式</label>
            <select id="m4PresetSelect"
              class="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-slate-200 focus:outline-none focus:border-cyan-400">
              <option value="first.last">first.last（名.姓）</option>
              <option value="firstlast">firstlast（名姓连写）</option>
              <option value="f.last">f.last（名首字母.姓）</option>
              <option value="flast">flast（名首字母+姓）</option>
              <option value="first_last">first_last（名_姓）</option>
              <option value="first-last">first-last（名-姓）</option>
              <option value="first">first（仅名）</option>
              <option value="last.first">last.first（姓.名）</option>
              <option value="custom_wildcard">自定义 ({}*{} 可选分隔符)</option>
            </select>
          </div>

          <div>
            <label class="block text-xs text-slate-400 mb-1">命名格式 / 手写自定义模板</label>
            <input id="m4PatternInput" type="text" value="first.last" placeholder="如 {first}*{last}（*表可选分隔符：无/./_/-）"
              class="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-emerald-300 mono focus:outline-none focus:border-cyan-400" />
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div class="text-xs text-slate-400 mono">
            示例预览（David Chan @ example.com）：<span id="m4PreviewText" class="text-emerald-300 font-semibold">david.chan@example.com</span>
          </div>
          <div class="flex items-center gap-2.5">
            <span id="m4StatusMsg" class="text-xs mono"></span>
            <button id="m4SaveBtn" type="button"
              class="px-4 py-2 rounded-xl cyber-btn text-slate-950 text-xs font-bold">
              💾 新增并写入数据库
            </button>
          </div>
        </div>
      </div>
    `;

    const mainEl = document.querySelector("main");
    if (mainEl) {
      mainEl.insertAdjacentElement("beforebegin", panel);
    } else {
      document.body.appendChild(panel);
    }

    const pwdInput = document.getElementById("m4AdminPwdInput");
    const remPwd = document.getElementById("m4RememberPwd");
    const presetSel = document.getElementById("m4PresetSelect");
    const patInput = document.getElementById("m4PatternInput");
    const prevEl = document.getElementById("m4PreviewText");

    const syncPwdStorage = () => {
      if (!pwdInput || !remPwd) return;
      if (remPwd.checked) sessionStorage.setItem("lp_m4_db_password", pwdInput.value);
      else sessionStorage.removeItem("lp_m4_db_password");
    };
    pwdInput.addEventListener("input", syncPwdStorage);
    remPwd.addEventListener("change", syncPwdStorage);

    const syncPreview = () => {
      if (prevEl && patInput) prevEl.textContent = renderSamplePreview(patInput.value);
    };

    presetSel.addEventListener("change", () => {
      if (presetSel.value === "custom_wildcard") {
        if (!patInput.value.includes("*")) {
          patInput.value = "{first}*{last}";
        }
        patInput.focus();
      } else {
        patInput.value = presetSel.value;
      }
      syncPreview();
    });
    patInput.addEventListener("input", syncPreview);

    document.getElementById("m4ScopeGlobal").addEventListener("click", () => {
      scopeMode = "global";
      applyScopeUI();
    });
    document.getElementById("m4ScopeSingle").addEventListener("click", () => {
      scopeMode = "single";
      applyScopeUI();
    });
    document.getElementById("m4CloseBtn").addEventListener("click", () => togglePanel(false));

    document.getElementById("m4SaveBtn").addEventListener("click", async () => {
      const statusMsg = document.getElementById("m4StatusMsg");
      const pwdVal = (pwdInput?.value || "").trim();
      const domVal = (document.getElementById("m4DomainInput")?.value || "").trim();
      const patVal = (patInput.value || "").trim();

      if (!pwdVal) {
        if (statusMsg) {
          statusMsg.className = "text-xs mono text-rose-400";
          statusMsg.textContent = "请先填写数据库管理员密码";
        }
        return;
      }
      if (scopeMode === "single" && !domVal) {
        if (statusMsg) {
          statusMsg.className = "text-xs mono text-rose-400";
          statusMsg.textContent = "请先填写单域名";
        }
        return;
      }

      if (statusMsg) {
        statusMsg.className = "text-xs mono text-cyan-300";
        statusMsg.textContent = "正在验证管理员密码并写入...";
      }

      try {
        const res = await fetch("/api/manual-patterns", {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            db_password: pwdVal,
            scope: scopeMode,
            domain: scopeMode === "single" ? domVal : "null",
            pattern: patVal,
          }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          if (statusMsg) {
            statusMsg.className = "text-xs mono text-rose-400";
            statusMsg.textContent = "⛔ " + (data.detail || "保存失败");
          }
          return;
        }
        if (statusMsg) {
          statusMsg.className = "text-xs mono text-emerald-300";
          statusMsg.textContent = "✅ " + (data.message || "已新增记录");
        }
        await refreshCurrentGlobalInfo();
      } catch (e) {
        if (statusMsg) {
          statusMsg.className = "text-xs mono text-rose-400";
          statusMsg.textContent = "网络异常：" + e.message;
        }
      }
    });

    applyScopeUI();
    syncPreview();
  }

  const mo = new MutationObserver(() => mountModule());
  mo.observe(document.documentElement, { childList: true, subtree: true });
  setInterval(mountModule, 800);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountModule);
  } else {
    mountModule();
  }
})();
