// 模式三：样本库管理模块（已明确有效邮箱写缓存/联动加分 & 历史邮箱沉淀命名规则）
(() => {
  if (window.__LP_MODE3_SAMPLES_LOADED__) return;
  window.__LP_MODE3_SAMPLES_LOADED__ = true;

  const state = {
    tab: "safe",
    acct: sessionStorage.getItem("lp_admin_account") || "",
    remember: true,
    safeText: "",
    histText: "",
    safeFileName: "",
    histFileName: "",
    lastResult: ""
  };

  const GUIDE_HTML = `
    <div id="lp-usage-guide" class="rounded-lg border border-sky-500/35 bg-sky-950/30 px-3.5 py-2.5 text-xs text-slate-200 leading-relaxed space-y-1">
      <div class="font-semibold text-sky-300">📖 使用说明</div>
      <div>1. <span class="text-amber-300 font-medium">管理账号</span>：上方输入管理账号并勾选“记住账号”，两个视图共用同一鉴权信息。</div>
      <div>2. <span class="text-emerald-300 font-medium">已明确有效邮箱</span>：直接按行粘贴邮箱（支持附带姓名，如 <code class="text-slate-300">Jane Doe, jane.doe@example.com</code>）或上传 <code class="text-slate-300">.csv/.xlsx</code>，写入 <code class="text-slate-300">safe</code> 缓存（10分）、沉淀命名规则并对同域名+同格式待定缓存联动加分。</div>
      <div>3. <span class="text-amber-300 font-medium">历史邮箱</span>：粘贴历史邮箱/域名或上传表格，仅用于沉淀域名与命名规则，不写入 <code class="text-slate-300">safe</code> 缓存、不修改现有缓存分值。</div>
    </div>
  `;

  function getPanelCard() {
    const all = Array.from(document.querySelectorAll("div, section, main"));
    let best = null;
    let bestArea = Infinity;
    for (const el of all) {
      if (el === document.body || el === document.documentElement) continue;
      const t = el.textContent || "";
      if (!t.includes("已知有效邮箱缓存直录") || !t.includes("返回工作台")) continue;
      const r = el.getBoundingClientRect();
      if (r.width >= 380 && r.height >= 160) {
        const area = r.width * r.height;
        if (area < bestArea) {
          bestArea = area;
          best = el;
        }
      }
    }
    return best;
  }

  function removeLegacyBlock(card) {
    Array.from(card.children).forEach((child) => {
      if (child.id === "lp-dual-workspace-box") return;
      const t = child.textContent || "";
      if (t.includes("返回工作台") || t.includes("ADMIN PRIVILEGED")) {
        child.style.display = "";
        return;
      }
      if (
        t.includes("数据库管理员密码") ||
        t.includes("验证管理员密码并入库") ||
        t.includes("直接粘贴已知有效邮箱") ||
        t.includes("上传有效邮箱表格")
      ) {
        child.style.display = "none";
      }
    });
  }

  function mountIfOpen() {
    const card = getPanelCard();
    if (!card) return;

    removeLegacyBlock(card);
    card.style.overflow = "visible";
    card.style.maxHeight = "none";

    const existing = card.querySelector("#lp-dual-workspace-box");
    if (existing) {
      if (!existing.querySelector("#lp-usage-guide")) {
        existing.insertAdjacentHTML("afterbegin", GUIDE_HTML);
      }
      return;
    }

    const box = document.createElement("div");
    box.id = "lp-dual-workspace-box";
    box.className = "w-full mt-3 rounded-xl border border-slate-700/80 bg-slate-900/85 p-4 space-y-4 text-slate-100";
    box.style.boxSizing = "border-box";
    box.style.overflow = "visible";

    box.innerHTML = `
      ${GUIDE_HTML}

      <div class="rounded-lg border border-slate-700/80 bg-slate-950/75 p-3">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div>
            <div class="text-xs font-semibold text-amber-300">👤 管理账号（双视图共用）</div>
            <div class="text-[11px] text-slate-400">“已明确有效邮箱”与“历史邮箱”共用此管理账号</div>
          </div>
          <div class="flex-1 flex flex-wrap items-center gap-2">
            <input type="text" id="lp-acct-input" value="${state.acct.replace(/"/g, "&quot;")}"
              placeholder="请输入管理账号（如 admin）..."
              class="flex-1 min-w-[160px] rounded-lg bg-slate-900 border border-slate-700 px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-amber-400" />
            <label class="inline-flex items-center gap-1 text-xs text-slate-300 cursor-pointer select-none">
              <input type="checkbox" id="lp-acct-remember" ${state.remember ? "checked" : ""} class="rounded border-slate-600 bg-slate-800" />
              <span>记住账号</span>
            </label>
          </div>
        </div>
      </div>

      <div class="rounded-lg border border-slate-700/80 bg-slate-950/75 p-1.5 flex gap-2">
        <button type="button" id="lp-tab-safe" class="flex-1 px-3 py-2 rounded-md text-xs font-semibold transition"></button>
        <button type="button" id="lp-tab-hist" class="flex-1 px-3 py-2 rounded-md text-xs font-semibold transition"></button>
      </div>

      <div class="rounded-lg border border-slate-700/80 bg-slate-950/65 p-3.5 space-y-3.5">
        <div id="lp-view-safe" class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-800">
            <div class="text-xs text-emerald-300/95">
              已明确有效邮箱：写入缓存库（safe 10分）、反推命名规则，并对同域名 + 同命名格式待定缓存邮箱联动加分。
            </div>
            <button type="button" id="lp-safe-tpl"
              class="px-2.5 py-1 text-xs rounded border border-emerald-400/40 text-emerald-200 hover:bg-emerald-500/15 transition">
              ⬇ 下载模板
            </button>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="block text-xs text-slate-300">方式一：直接粘贴已知有效邮箱</label>
              <textarea id="lp-safe-text" rows="4"
                placeholder="例如（每行一条，支持仅填邮箱或附带姓名）：\njane.doe@example.com\nJane Doe, jane.doe@example.com"
                class="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-emerald-400"></textarea>
            </div>
            <div class="space-y-1 flex flex-col justify-between">
              <div>
                <label class="block text-xs text-slate-300">方式二：上传有效邮箱表格（.csv / .xlsx）</label>
                <input type="file" id="lp-safe-file" accept=".csv,.xlsx"
                  class="mt-1.5 block w-full text-xs text-slate-300 file:mr-2.5 file:py-1.5 file:px-2.5 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-emerald-500/20 file:text-emerald-200 hover:file:bg-emerald-500/30 cursor-pointer" />
                <div id="lp-safe-file-lbl" class="text-[11px] text-slate-400 mt-1">含 email 列即可，可选 full_name 列</div>
              </div>
              <div class="flex justify-end pt-2">
                <button type="button" id="lp-safe-clear"
                  class="px-2.5 py-1 rounded border border-slate-700 text-xs text-slate-300 hover:bg-slate-800 transition">
                  清空
                </button>
              </div>
            </div>
          </div>
        </div>

        <div id="lp-view-hist" class="hidden space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-800">
            <div class="text-xs text-amber-200/95">
              历史邮箱：仅用于优化域名与沉淀命名规则（不写 safe 缓存、不联动加分；支持单条/多行输入或 .csv/.xlsx 表格）。
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <button type="button" id="lp-hist-tpl"
                class="px-2.5 py-1 text-xs rounded border border-amber-400/40 text-amber-200 hover:bg-amber-500/15 transition">
                ⬇ 下载模板
              </button>
              <button type="button" id="lp-open-dc-modal-btn"
                class="px-2.5 py-1 text-xs rounded border border-cyan-400/50 bg-cyan-500/15 text-cyan-200 hover:bg-cyan-500/25 font-medium transition">
                📥 导入公司-域名表
              </button>
            </div>
          </div>

          <div id="lp-dc-import-modal" class="hidden fixed inset-0 z-[100000] items-center justify-center bg-slate-950/80 p-4">
            <div class="w-full max-w-lg rounded-xl border border-cyan-500/40 bg-slate-900 p-5 space-y-4 text-slate-100 shadow-2xl">
              <div class="flex items-center justify-between border-b border-slate-800 pb-2.5">
                <div class="text-sm font-semibold text-cyan-300">导入公司名与域名表 → domain_patterns</div>
                <button type="button" id="lp-dc-close-btn" class="text-slate-400 hover:text-white text-sm">✕</button>
              </div>
              <div class="space-y-1">
                <label class="block text-xs font-medium text-amber-300">数据库管理员密码 *</label>
                <input type="password" id="lp-dc-db-pwd" placeholder="请输入数据库管理员密码..."
                  class="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-cyan-400" />
              </div>
              <div class="space-y-1">
                <label class="block text-xs font-medium text-slate-200">上传公司名 + 域名表格（.csv / .xlsx） *</label>
                <input type="file" id="lp-dc-file" accept=".csv,.xlsx,.xls"
                  class="block w-full text-xs text-slate-300 file:mr-2.5 file:py-1.5 file:px-2.5 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-cyan-500/20 file:text-cyan-200 hover:file:bg-cyan-500/30 cursor-pointer" />
                <div class="text-[11px] text-slate-400">支持无邮箱表格，包含公司名（company_name / 公司）与域名（domain / 域名）列即可。</div>
              </div>
              <div id="lp-dc-msg" class="hidden text-xs rounded-lg p-2.5"></div>
              <div class="flex justify-end gap-2 pt-2 border-t border-slate-800">
                <button type="button" id="lp-dc-cancel-btn"
                  class="px-3 py-1.5 rounded-lg border border-slate-700 text-xs text-slate-300 hover:bg-slate-800">取消</button>
                <button type="button" id="lp-dc-submit-btn"
                  class="px-3.5 py-1.5 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-semibold text-xs">校验密码并写入数据库</button>
              </div>
            </div>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="block text-xs text-slate-300">方式一：单条/多行粘贴历史邮箱或域名</label>
              <textarea id="lp-hist-text" rows="4"
                placeholder="例如（每行一条，建议附带姓名以提高规则准确率）：\nJane Doe, jane.doe@example.com\nJohn Smith, john.smith@example.com\nexample.com"
                class="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-amber-400"></textarea>
            </div>
            <div class="space-y-1 flex flex-col justify-between">
              <div>
                <label class="block text-xs text-slate-300">方式二：上传历史邮箱表格（.csv / .xlsx）</label>
                <input type="file" id="lp-hist-file" accept=".csv,.xlsx"
                  class="mt-1.5 block w-full text-xs text-slate-300 file:mr-2.5 file:py-1.5 file:px-2.5 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-amber-500/20 file:text-amber-200 hover:file:bg-amber-500/30 cursor-pointer" />
                <div id="lp-hist-file-lbl" class="text-[11px] text-slate-400 mt-1">支持 email（或 domain）列，可选 full_name 列</div>
              </div>
              <div class="flex justify-end pt-2">
                <button type="button" id="lp-hist-clear"
                  class="px-2.5 py-1 rounded border border-slate-700 text-xs text-slate-300 hover:bg-slate-800 transition">
                  清空
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="pt-3 border-t border-slate-800 space-y-2">
          <button type="button" id="lp-submit-btn"
            class="w-full py-2.5 px-4 rounded-lg font-semibold text-xs sm:text-sm transition"></button>
          <div id="lp-result-box" class="${state.lastResult ? "" : "hidden"} text-xs rounded-lg p-2.5 bg-slate-900 border border-slate-700 text-slate-200 whitespace-pre-line">${state.lastResult}</div>
        </div>
      </div>
    `;

    card.appendChild(box);

    const acctInput = document.getElementById("lp-acct-input");
    const acctRemember = document.getElementById("lp-acct-remember");
    const tabSafe = document.getElementById("lp-tab-safe");
    const tabHist = document.getElementById("lp-tab-hist");
    const viewSafe = document.getElementById("lp-view-safe");
    const viewHist = document.getElementById("lp-view-hist");
    const safeTa = document.getElementById("lp-safe-text");
    const histTa = document.getElementById("lp-hist-text");
    const safeFile = document.getElementById("lp-safe-file");
    const histFile = document.getElementById("lp-hist-file");
    const safeFileLbl = document.getElementById("lp-safe-file-lbl");
    const histFileLbl = document.getElementById("lp-hist-file-lbl");
    const submitBtn = document.getElementById("lp-submit-btn");
    const resultBox = document.getElementById("lp-result-box");

    safeTa.value = state.safeText;
    histTa.value = state.histText;
    if (state.safeFileName) safeFileLbl.textContent = state.safeFileName;
    if (state.histFileName) histFileLbl.textContent = state.histFileName;

    tabSafe.textContent = "✅ 已明确有效邮箱（写缓存 & 联动加分）";
    tabHist.textContent = "🕘 历史邮箱（仅优化域名与命名规则）";

    function renderTab() {
      const isSafe = state.tab === "safe";
      viewSafe.classList.toggle("hidden", !isSafe);
      viewHist.classList.toggle("hidden", isSafe);

      tabSafe.className = isSafe
        ? "flex-1 px-3 py-2 rounded-md text-xs font-semibold transition bg-emerald-500/20 text-emerald-300 border border-emerald-400/50"
        : "flex-1 px-3 py-2 rounded-md text-xs font-semibold transition bg-slate-900 text-slate-300 border border-slate-700 hover:border-emerald-400/40";

      tabHist.className = !isSafe
        ? "flex-1 px-3 py-2 rounded-md text-xs font-semibold transition bg-amber-500/20 text-amber-300 border border-amber-400/50"
        : "flex-1 px-3 py-2 rounded-md text-xs font-semibold transition bg-slate-900 text-slate-300 border border-slate-700 hover:border-amber-400/40";

      if (isSafe) {
        submitBtn.className = "w-full py-2.5 px-4 rounded-lg font-semibold text-xs sm:text-sm transition bg-emerald-500 hover:bg-emerald-400 text-slate-950";
        submitBtn.textContent = "⚡ 确认并写入有效邮箱缓存 & 规则";
      } else {
        submitBtn.className = "w-full py-2.5 px-4 rounded-lg font-semibold text-xs sm:text-sm transition bg-amber-500 hover:bg-amber-400 text-slate-950";
        submitBtn.textContent = "⚡ 确认并沉淀历史命名规则（不写 safe 缓存）";
      }
    }

    const saveAcct = () => {
      state.acct = acctInput.value.trim();
      state.remember = acctRemember.checked;
      if (state.remember) sessionStorage.setItem("lp_admin_account", state.acct);
      else sessionStorage.removeItem("lp_admin_account");
    };
    acctInput.addEventListener("input", saveAcct);
    acctRemember.addEventListener("change", saveAcct);
    safeTa.addEventListener("input", () => { state.safeText = safeTa.value; });
    histTa.addEventListener("input", () => { state.histText = histTa.value; });

    safeFile.addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      state.safeFileName = f ? `已选择：${f.name}` : "";
      safeFileLbl.textContent = state.safeFileName || "含 email 列即可，可选 full_name 列";
    });
    histFile.addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      state.histFileName = f ? `已选择：${f.name}` : "";
      histFileLbl.textContent = state.histFileName || "支持 email（或 domain）列，可选 full_name 列";
    });

    document.getElementById("lp-safe-clear").addEventListener("click", () => {
      state.safeText = ""; state.safeFileName = ""; safeTa.value = ""; safeFile.value = "";
      safeFileLbl.textContent = "含 email 列即可，可选 full_name 列";
    });
    document.getElementById("lp-hist-clear").addEventListener("click", () => {
      state.histText = ""; state.histFileName = ""; histTa.value = ""; histFile.value = "";
      histFileLbl.textContent = "支持 email（或 domain）列，可选 full_name 列";
    });

    const dl = (fn, txt) => {
      const b = new Blob(["\uFEFF" + txt], { type: "text/csv;charset=utf-8;" });
      const u = URL.createObjectURL(b);
      const a = document.createElement("a");
      a.href = u; a.download = fn; a.click(); URL.revokeObjectURL(u);
    };
    document.getElementById("lp-safe-tpl").addEventListener("click", () => dl("safe_email_samples_template.csv", "full_name,email\nJane Doe,jane.doe@example.com\n"));
    document.getElementById("lp-hist-tpl").addEventListener("click", () => dl("historical_pattern_samples_template.csv", "company_name,domain,full_name,email\nExample Corp,example.com,,\n"));

    const dcModal = document.getElementById("lp-dc-import-modal");
    const dcOpenBtn = document.getElementById("lp-open-dc-modal-btn");
    const dcCloseBtn = document.getElementById("lp-dc-close-btn");
    const dcCancelBtn = document.getElementById("lp-dc-cancel-btn");
    const dcSubmitBtn = document.getElementById("lp-dc-submit-btn");
    const dcPwdInput = document.getElementById("lp-dc-db-pwd");
    const dcFileInput = document.getElementById("lp-dc-file");
    const dcMsgBox = document.getElementById("lp-dc-msg");

    function showDcMsg(txt, isErr) {
      if (!dcMsgBox) return;
      dcMsgBox.classList.remove("hidden");
      dcMsgBox.className = isErr
        ? "text-xs rounded-lg p-2.5 bg-rose-950/80 border border-rose-500/40 text-rose-200"
        : "text-xs rounded-lg p-2.5 bg-emerald-950/80 border border-emerald-500/40 text-emerald-200";
      dcMsgBox.textContent = txt;
    }

    function toggleDcModal(show) {
      if (!dcModal) return;
      if (show && dcModal.parentElement !== document.body) {
        document.body.appendChild(dcModal);
      }
      dcModal.classList.toggle("hidden", !show);
      dcModal.classList.toggle("flex", show);
      if (show) {
        dcModal.style.cssText = "position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;background:rgba(2,6,23,0.85);visibility:visible;opacity:1;";
      } else {
        dcModal.style.display = "none";
      }
      if (show && dcMsgBox) {
        dcMsgBox.classList.add("hidden");
        dcMsgBox.textContent = "";
      }
    }

    dcOpenBtn?.addEventListener("click", () => toggleDcModal(true));
    dcCloseBtn?.addEventListener("click", () => toggleDcModal(false));
    dcCancelBtn?.addEventListener("click", () => toggleDcModal(false));

    dcSubmitBtn?.addEventListener("click", async () => {
      const pwdVal = (dcPwdInput?.value || "").trim();
      const fObj = dcFileInput?.files?.[0] || null;
      if (!pwdVal) {
        showDcMsg("请先输入数据库管理员密码", true);
        return;
      }
      if (!fObj) {
        showDcMsg("请选择包含公司名与域名的 .csv 或 .xlsx 表格", true);
        return;
      }
      const fd = new FormData();
      fd.append("db_password", pwdVal);
      fd.append("admin_account", (acctInput?.value || "").trim() || "admin");
      fd.append("file", fObj);

      dcSubmitBtn.disabled = true;
      const prevTxt = dcSubmitBtn.textContent;
      dcSubmitBtn.textContent = "校验密码并写入中...";
      try {
        const resp = await fetch("/api/admin/import-historical-patterns", { method: "POST", body: fd });
        const raw = await resp.text();
        let data = {};
        try { data = JSON.parse(raw); } catch (_) { data = { detail: raw }; }
        if (!resp.ok) throw new Error(data.detail || `请求失败 (${resp.status})`);
        showDcMsg(
          `写入成功：处理 ${data.processed_count ?? 0} 条，涉及 ${data.domains_count ?? 0} 个域名，新建 ${data.patterns_created ?? 0} 条、更新 ${data.patterns_updated ?? 0} 条。`,
          false
        );
      } catch (err) {
        showDcMsg("写入失败：" + (err.message || err), true);
      } finally {
        dcSubmitBtn.disabled = false;
        dcSubmitBtn.textContent = prevTxt;
      }
    });

    tabSafe.addEventListener("click", () => { state.tab = "safe"; renderTab(); });
    tabHist.addEventListener("click", () => { state.tab = "hist"; renderTab(); });
    renderTab();

    submitBtn.addEventListener("click", async () => {
      const acctVal = (acctInput.value || "").trim();
      if (!acctVal) {
        alert("请先填写管理账号");
        return;
      }
      const isSafe = state.tab === "safe";
      const rawText = isSafe ? safeTa.value : histTa.value;
      const fileObj = isSafe
        ? (safeFile.files && safeFile.files[0] ? safeFile.files[0] : null)
        : (histFile.files && histFile.files[0] ? histFile.files[0] : null);
      if (!rawText.trim() && !fileObj) {
        alert("请先输入内容或上传表格");
        return;
      }

      const fd = new FormData();
      fd.append("db_password", acctVal);
      fd.append("admin_account", acctVal);
      fd.append("raw_text", rawText || "");
      if (fileObj) fd.append("file", fileObj);

      const endpoint = isSafe ? "/api/admin/import-safe-samples" : "/api/admin/import-historical-patterns";
      submitBtn.disabled = true;
      const oldTxt = submitBtn.textContent;
      submitBtn.textContent = "提交处理中...";
      try {
        const resp = await fetch(endpoint, { method: "POST", body: fd });
        const raw = await resp.text();
        let data = {};
        try { data = JSON.parse(raw); } catch (_) { data = { detail: raw }; }
        if (!resp.ok) throw new Error(data.detail || `请求失败 (${resp.status})`);
        const msg = isSafe
          ? `✅ 已入库：处理 ${data.processed_count ?? data.total_processed ?? data.imported_count ?? "-"} 条，联动加分 ${data.boosted_cache_rows ?? data.total_boosted_cache_rows ?? 0} 条`
          : `✅ 历史规则已沉淀：处理 ${data.processed_count} 条，涉及 ${data.domains_count} 个域名，新建 ${data.patterns_created} 条、更新 ${data.patterns_updated} 条`;
        state.lastResult = msg;
        resultBox.textContent = msg;
        resultBox.classList.remove("hidden");
      } catch (err) {
        alert("提交失败：" + (err.message || err));
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = oldTxt;
      }
    });
  }

  document.addEventListener("click", () => setTimeout(mountIfOpen, 60));
  const mo = new MutationObserver(() => mountIfOpen());
  mo.observe(document.body || document.documentElement, { childList: true, subtree: true });
  setTimeout(mountIfOpen, 200);
})();
