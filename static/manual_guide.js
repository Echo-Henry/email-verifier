(function () {
  if (window.__manualGuideInitialized) return;
  window.__manualGuideInitialized = true;

  const GUIDE_HTML = `
  <div id="userGuideModal" class="fixed inset-0 z-50 hidden items-center justify-center bg-black/70 backdrop-blur-xs p-4" role="dialog" aria-modal="true" aria-labelledby="userGuideTitle">
    <div class="w-full max-w-3xl max-h-[86vh] flex flex-col rounded-2xl border border-slate-700 bg-slate-900 text-slate-100 shadow-2xl overflow-hidden">
      <div class="flex items-center justify-between px-5 py-3.5 border-b border-slate-800 bg-slate-950/70">
        <div class="flex items-center gap-2.5">
          <span class="text-base">📖</span>
          <h2 id="userGuideTitle" class="text-sm sm:text-base font-semibold text-cyan-300">企业邮箱智能核验与命名格式系统 — 使用说明</h2>
        </div>
        <button id="closeUserGuideBtn" type="button" class="px-2.5 py-1 text-xs rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer">
          关闭 (Esc)
        </button>
      </div>

      <div class="p-5 overflow-y-auto space-y-5 text-xs sm:text-sm leading-relaxed text-slate-300">
        <section class="space-y-2">
          <h3 class="text-sm font-semibold text-white">一、 核心功能与日常流程</h3>
          <ul class="list-disc pl-5 space-y-1.5">
            <li><strong class="text-cyan-300">模式一：邮箱核验</strong>：输入或导入邮箱列表进行核验，按可用性、全收域（Catch-All）、防护域（如 Outlook/M365）与无效拦截分类展示。</li>
            <li><strong class="text-cyan-300">模式二：邮箱生成</strong>：结合姓名与目标域名，按规则库优先匹配专属格式；若无专属格式，则回退使用 <code class="px-1 py-0.5 rounded bg-slate-800 text-amber-300">domain='null'</code> 通用规则生成候选邮箱。</li>
            <li><strong class="text-cyan-300">样本库管理</strong>：录入已验证的真实邮箱样本，沉淀命名规律与可信度。</li>
            <li><strong class="text-cyan-300">🧩 命名格式配置</strong>：输入数据库管理员密码后，可向通用规则（<code class="px-1 py-0.5 rounded bg-slate-800 text-amber-300">domain='null'</code>）或单个企业域名添加/追加命名格式。</li>
          </ul>
        </section>

        <section class="space-y-2">
          <h3 class="text-sm font-semibold text-white">二、 命名格式变量、通配符 * 与多格式累积</h3>
          <ul class="list-disc pl-5 space-y-1.5">
            <li><strong class="text-cyan-300">支持变量</strong>：<code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">{first}</code>（名）、<code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">{last}</code>（姓）、<code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">{f}</code>（名首字母）、<code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">{l}</code>（姓首字母）。</li>
            <li><strong class="text-cyan-300">* 可选分隔符</strong>：下拉菜单选择 <strong class="text-white">自定义 ({}*{} 可选分隔符)</strong> 或手写如 <code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">{first}*{last}</code> 时，<code class="text-amber-300">*</code> 表示“可有可无的分隔符”，会自动展开为无分隔符以及 <code class="text-slate-200">.</code>、<code class="text-slate-200">_</code>、<code class="text-slate-200">-</code> 等常见组合。</li>
            <li><strong class="text-cyan-300">逗号分隔追加（,）</strong>：同一域名（含 <code class="px-1 py-0.5 rounded bg-slate-800 text-amber-300">domain='null'</code>）多次写入新格式时不会覆盖旧规则，而是去重后追加到 <code class="px-1 py-0.5 rounded bg-slate-800 text-emerald-300">pattern</code> 字段并以英文逗号 <code class="px-1 py-0.5 rounded bg-slate-800 text-amber-300">,</code> 分隔。</li>
          </ul>
        </section>

        <section class="space-y-2">
          <h3 class="text-sm font-semibold text-white">三、 常见问题提示</h3>
          <ul class="list-disc pl-5 space-y-1.5">
            <li><strong class="text-cyan-300">写入提示密码错误</strong>：确认数据库管理员密码输入无误；密码与敏感配置请勿在群聊或公开文档中明文转发。</li>
            <li><strong class="text-cyan-300">页面未显示最新改动</strong>：请使用 <code class="px-1 py-0.5 rounded bg-slate-800 text-slate-200">Ctrl + Shift + R</code>（Mac 为 <code class="px-1 py-0.5 rounded bg-slate-800 text-slate-200">Cmd + Shift + R</code>）强制刷新浏览器缓存。</li>
          </ul>
        </section>
      </div>
    </div>
  </div>`;

  function mountGuide() {
    if (!document.getElementById("userGuideModal")) {
      const wrap = document.createElement("div");
      wrap.innerHTML = GUIDE_HTML.trim();
      document.body.appendChild(wrap.firstElementChild);
    }

    if (!document.getElementById("openUserGuideBtn")) {
      const btn = document.createElement("button");
      btn.id = "openUserGuideBtn";
      btn.type = "button";
      btn.textContent = "📖 使用说明";
      btn.className = "px-3 py-1.5 text-xs font-medium rounded-lg border border-cyan-500/40 bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-200 transition cursor-pointer";

      const mode4Btn = Array.from(document.querySelectorAll("button, a")).find((el) =>
        (el.textContent || "").includes("命名格式配置")
      );
      if (mode4Btn && mode4Btn.parentElement) {
        mode4Btn.parentElement.appendChild(btn);
      } else {
        const header = document.querySelector("header") || document.body;
        header.appendChild(btn);
      }
    }

    const modal = document.getElementById("userGuideModal");
    const openBtn = document.getElementById("openUserGuideBtn");
    const closeBtn = document.getElementById("closeUserGuideBtn");

    const openModal = () => {
      if (!modal) return;
      modal.classList.remove("hidden");
      modal.classList.add("flex");
    };

    const closeModal = () => {
      if (!modal) return;
      modal.classList.add("hidden");
      modal.classList.remove("flex");
    };

    openBtn?.addEventListener("click", openModal);
    closeBtn?.addEventListener("click", closeModal);
    modal?.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && modal && !modal.classList.contains("hidden")) {
        closeModal();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountGuide);
  } else {
    mountGuide();
  }
})();
