/* 個人用の利用分析ビュー（/usage）。ゲスト本文・キーは扱わない。 */
(function () {
  function fmt(n, digits) {
    if (n == null || n === "" || Number.isNaN(Number(n))) return "—";
    const x = Number(n);
    return (digits != null) ? x.toFixed(digits) : String(x);
  }
  function kindLabel(k) {
    if (k === "measured") return "実測";
    if (k === "estimated") return "推定";
    if (k === "mixed") return "実測+推定";
    return k || "—";
  }
  function kindClass(k) {
    return "kind-" + (k === "measured" || k === "estimated" || k === "mixed" ? k : "mixed");
  }

  async function load() {
    const status = document.getElementById("status");
    try {
      const r = await fetch("/api/usage/analysis");
      const j = await r.json();
      if (!j.ok && j.reason === "disabled") {
        status.textContent = "Notion 利用ログが未設定です（TEATENDER_USAGE_DB_ID）。";
        return;
      }
      if (!j.ok) {
        status.textContent = "取得に失敗しました: " + (j.reason || j.error || "unknown");
        return;
      }
      const fc = j.forecast || {};
      status.innerHTML =
        (j.month || "") + " ・ " + (j.shows || 0) + " 番組" +
        (fc.weak ? ' <span class="weak">（予測は弱い・データ不足）</span>' : "");

      const forecastBody = document.getElementById("forecastBody");
      document.getElementById("forecastCard").hidden = false;
      forecastBody.textContent = [
        fc.weak_note || "",
        "入力データ: " + (fc.shows_used || 0) + " 番組 / モデル: " + (fc.model || "—"),
        "目標 " + (fc.target_shows || 60) + " 回 × " + (fc.target_min_per_show || 10) + " 分 → 1番組あたり約 ¥" + fmt(fc.yen_per_show_at_target, 2),
        "今月予測: ¥" + fmt(fc.month_projection_jpy, 1) + "（実績 ¥" + fmt(fc.month_used_jpy, 1) + " / 上限 ¥" + fmt(fc.month_cap_jpy, 1) + "）",
        "来月予測（同ペース）: ¥" + fmt(fc.next_month_projection_jpy, 1),
        "上限到達まであと約 " + (fc.shows_until_cap != null ? fc.shows_until_cap + " 番組" : "—") +
          (fc.hit_cap_at_show_index != null ? "（通し番号 " + fc.hit_cap_at_show_index + " 付近）" : ""),
        "為替 USD→JPY: " + fmt(fc.usd_jpy, 2),
      ].filter(Boolean).join("\n");

      const units = j.unit_costs || {};
      document.getElementById("unitsCard").hidden = false;
      document.getElementById("unitsBody").textContent = [
        "円 / 番組分: " + fmt(units.yen_per_show_min, 4),
        "円 / ゲスト文字: " + fmt(units.yen_per_guest_char, 6),
        "円 / AI文字: " + fmt(units.yen_per_ai_char, 6),
      ].join("\n");

      const tbody = document.querySelector("#aiTable tbody");
      tbody.innerHTML = "";
      document.getElementById("tableCard").hidden = false;
      (j.per_ai || []).forEach((row) => {
        const tr = document.createElement("tr");
        const tokKind = kindLabel(row.llm_tokens_kind);
        const estKind = kindLabel(row.estimate_kind);
        const u = row.unit_costs || {};
        tr.innerHTML =
          "<td>" + (row.provider || "—") + "</td>" +
          "<td>" + fmt(row.shows) + "</td>" +
          "<td><span class=\"" + kindClass(row.llm_tokens_kind) + "\">" + tokKind + "</span> " +
            "in " + fmt(row.llm_in_tokens) + " / out " + fmt(row.llm_out_tokens) +
            (row.thoughts_tokens ? (" / th " + fmt(row.thoughts_tokens)) : "") +
            "<br>有料呼び出し " + fmt(row.paid_llm_calls) + "</td>" +
          "<td><span class=\"" + kindClass(row.tts_chars_kind) + "\">" + kindLabel(row.tts_chars_kind) + "</span> " +
            "Chirp " + fmt(row.chirp_chars) + " / GeminiTTS " + fmt(row.gemini_tts_chars) + "</td>" +
          "<td>" + fmt(row.stt_sec, 1) + "</td>" +
          "<td>¥" + fmt(row.yen_total, 2) + "</td>" +
          "<td>¥" + fmt(row.estimated_jpy, 2) +
            " <span class=\"" + kindClass(row.estimate_kind) + "\">(" + estKind + ")</span></td>" +
          "<td>分 " + fmt(u.yen_per_show_min, 4) +
            "<br>客 " + fmt(u.yen_per_guest_char, 6) +
            "<br>AI " + fmt(u.yen_per_ai_char, 6) + "</td>";
        tbody.appendChild(tr);
      });
      if (!(j.per_ai || []).length) {
        const tr = document.createElement("tr");
        tr.innerHTML = "<td colspan=\"8\">まだ番組記録がありません</td>";
        tbody.appendChild(tr);
      }

      const corr = (fc.correlations) || {};
      document.getElementById("corrCard").hidden = false;
      document.getElementById("corrBody").textContent = [
        "円 vs 番組分: " + fmt(corr.yen_vs_show_min, 4),
        "円 vs ゲスト文字: " + fmt(corr.yen_vs_guest_chars, 4),
        "円 vs AI文字: " + fmt(corr.yen_vs_ai_chars, 4),
        "円 vs AI平均返答文字: " + fmt(corr.yen_vs_avg_ai_reply, 4),
        "円 vs 割り込み: " + fmt(corr.yen_vs_barge_ins, 4),
        "円 vs 言い直し: " + fmt(corr.yen_vs_redos, 4),
        "円 vs ゲスト話割合: " + fmt(corr.yen_vs_guest_share, 4),
        "",
        "※ 相関係数のみ（因果の主張ではありません）",
      ].join("\n");
    } catch (e) {
      status.textContent = "読み込みエラー";
    }
  }
  load();
})();
