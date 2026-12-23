// 模式二：邮箱生成模块（含批次进度追踪与组合结果渲染）
(() => {
  const STATUS_CN = {
    queued: "排队中",
    running: "执行中",
    completed: "已完成",
    failed: "失败"
  };

  let activeBatchId = null;

  function getAuthHeaders(extra = {}) {
    const token =
      (typeof accessToken !== "undefined" && accessToken) ||
      localStorage.getItem("lp_access_token") ||
      localStorage.getItem("access_token") ||
      sessionStorage.getItem("access_token") ||
      "";
    return token ? Object.assign({ "X-Access-Token": token }, extra) : extra;
  }

  function escHtml(v) {
    return String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function ensureBatchProgressBar() {
    const previewSec = document.getElementById("batchGenPreviewSection");
    if (!previewSec) return;

    const titleEl = previewSec.querySelector("h3");
    if (titleEl && !titleEl.querySelector("#batchGenSummaryBadge")) {
      titleEl.innerHTML = `<span>📊</span> 待验证邮箱表生成进度与组合结果 <span id="batchGenSummaryBadge" class="text-xs mono px-2.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"></span>`;
    }

    if (!document.getElementById("mode2BatchTabs")) {
      const tabs = document.createElement("div");
      tabs.id = "mode2BatchTabs";
      tabs.className = "flex gap-2 overflow-x-auto pb-2 border-b border-slate-800/80";

      const prog = document.createElement("div");
      prog.id = "mode2BatchProgressBox";
      prog.className = "space-y-1.5";
      prog.innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span id="mode2BatchStatusText" class="text-slate-300 mono">状态：-</span>
          <span id="mode2BatchPctText" class="text-cyan-300 mono">0 / 0 (0%)</span>
          <span id="mode2BatchCurrentText" class="text-purple-300 mono"></span>
        </div>
        <div class="w-full h-2.5 rounded-full bg-slate-900 border border-slate-800 overflow-hidden">
          <div id="mode2BatchBar" class="h-full bg-gradient-to-r from-purple-500 to-cyan-400 transition-all duration-200" style="width:0%"></div>
        </div>
      `;

      const headerDiv = previewSec.firstElementChild;
      if (headerDiv) {
        headerDiv.insertAdjacentElement("afterend", tabs);
        tabs.insertAdjacentElement("afterend", prog);
      }
    }
  }

  async function refreshMode2Batches() {
    ensureBatchProgressBar();
    const tabsEl = document.getElementById("mode2BatchTabs");
    if (!tabsEl) return;

    try {
      const res = await fetch("/api/gen-batches", { headers: getAuthHeaders() });
      if (!res.ok) return;
      const data = await res.json();
      const batches = data.batches || [];
      if (!batches.length) return;

      if (!activeBatchId || !batches.some((b) => b.batch_id === activeBatchId)) {
        activeBatchId = batches[0].batch_id;
      }

      tabsEl.innerHTML = batches
        .map((b) => {
          const isSel = b.batch_id === activeBatchId;
          return `
            <button type="button" data-batch-id="${escHtml(b.batch_id)}"
              class="shrink-0 px-3 py-1.5 rounded-lg border text-left text-xs transition ${
                isSel
                  ? "border-cyan-400 bg-cyan-500/15 text-white"
                  : "border-slate-700 bg-slate-900/80 text-slate-300 hover:border-slate-500"
              }">
              <div class="font-semibold">${escHtml(b.source_file)}</div>
              <div class="text-[11px] mono text-slate-400">${escHtml(STATUS_CN[b.status] || b.status)} · ${b.progress_pct}% (${b.processed}/${b.total})</div>
            </button>
          `;
        })
        .join("");

      tabsEl.querySelectorAll("button[data-batch-id]").forEach((btn) => {
        btn.onclick = async () => {
          activeBatchId = btn.getAttribute("data-batch-id");
          await refreshMode2Batches();
          await refreshMode2ActiveBatch();
        };
      });
    } catch (_) {}
  }

  async function refreshMode2ActiveBatch() {
    if (!activeBatchId) return;
    try {
      const res = await fetch(`/api/gen-batches/${encodeURIComponent(activeBatchId)}`, {
        headers: getAuthHeaders()
      });
      if (!res.ok) return;
      const d = await res.json();

      if (typeof lastGeneratedCsvContent !== "undefined" && d.csv_content) {
        lastGeneratedCsvContent = d.csv_content;
        lastGeneratedFilename = d.filename || `${d.batch_id}.csv`;
      }

      const s = d.stats || {};
      const badge = document.getElementById("batchGenSummaryBadge");
      if (badge) {
        badge.textContent = `共 ${s.total ?? d.total} 行 · 成功生成 ${s.generated ?? 0} 行 · 命中规则 ${s.rule_matched ?? 0} · 联网补全域名 ${s.web_searched ?? 0} · 未检测到域名 ${s.not_found ?? 0}`;
      }

      const stEl = document.getElementById("mode2BatchStatusText");
      const pctEl = document.getElementById("mode2BatchPctText");
      const curEl = document.getElementById("mode2BatchCurrentText");
      const barEl = document.getElementById("mode2BatchBar");
      if (stEl) stEl.textContent = `批次 ${d.batch_id} · ${STATUS_CN[d.status] || d.status}`;
      if (pctEl) pctEl.textContent = `${d.processed} / ${d.total} (${d.progress_pct}%)`;
      if (curEl) curEl.textContent = d.status === "running" ? `当前：${d.current_item || "..."}` : d.error || "";
      if (barEl) barEl.style.width = `${d.progress_pct || 0}%`;

      const tbody = document.getElementById("batchGenPreviewBody");
      if (tbody) {
        tbody.innerHTML = (d.items || [])
          .map((r) => {
            const isNotFound = r.domain_status === "domain_not_found";
            return `
              <tr class="hover:bg-slate-900/60">
                <td class="py-2.5 px-3 font-medium text-white">${escHtml(r.full_name || "-")}</td>
                <td class="py-2.5 px-3 text-slate-300">${escHtml(r.company || "-")}</td>
                <td class="py-2.5 px-3 mono ${isNotFound ? "text-rose-400 font-bold" : "text-cyan-300"}">${escHtml(r.resolved_domain || "-")}</td>
                <td class="py-2.5 px-3 mono ${isNotFound ? "text-rose-400" : "text-purple-300"}">${escHtml(r.matched_pattern || "-")}</td>
                <td class="py-2.5 px-3 mono text-emerald-300 break-all">${r.email ? escHtml(r.email) : "<span class='text-rose-400'>未检测到该域名</span>"}</td>
              </tr>
            `;
          })
          .join("");
      }

      const sec = document.getElementById("batchGenPreviewSection");
      if (sec && (d.items || []).length > 0) {
        sec.classList.remove("hidden");
      }
    } catch (_) {}
  }

  window.runBatchGenerate = async function () {
    if (typeof selectedGenFile === "undefined" || !selectedGenFile) return;
    const btn = document.getElementById("batchGenBtn");
    const status = document.getElementById("batchGenStatus");
    const maxCands = document.getElementById("genMaxCands")?.value || "6";

    if (btn) {
      btn.disabled = true;
      btn.textContent = "正在创建批量生成批次...";
    }
    if (status) status.classList.add("hidden");

    try {
      const rawNullLim = (document.getElementById("batchNullPatternLimit")?.value ?? "10").toString().trim();
      const normNullLim = (typeof normalizeBatchNullLimit === "function")
        ? normalizeBatchNullLimit(rawNullLim)
        : (rawNullLim.toLowerCase() === "all"
            ? "all"
            : (/^\d+$/.test(rawNullLim) && parseInt(rawNullLim, 10) > 0 ? String(parseInt(rawNullLim, 10)) : "10"));

      const fd = new FormData();
      fd.append("file", selectedGenFile);
      fd.append("max_candidates", maxCands);
      fd.append("null_pattern_limit", normNullLim);

      const res = await fetch("/api/gen-batches", {
        method: "POST",
        headers: getAuthHeaders(),
        body: fd
      });
      const data = await res.json();
      if (!res.ok) {
        if (status) {
          status.className = "text-xs text-rose-400";
          status.textContent = "⛔ " + (data.detail || "创建批量生成批次失败");
          status.classList.remove("hidden");
        }
        return;
      }

      activeBatchId = data.batch_id;
      document.getElementById("batchGenPreviewSection")?.classList.remove("hidden");
      await refreshMode2Batches();
      await refreshMode2ActiveBatch();
    } catch (_) {
      if (status) {
        status.className = "text-xs text-rose-400";
        status.textContent = "网络请求异常，请检查服务器连接";
        status.classList.remove("hidden");
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "🚀 批量生成待验证邮箱表";
      }
    }
  };

  setInterval(async () => {
    await refreshMode2Batches();
    await refreshMode2ActiveBatch();
  }, 1500);
})();
