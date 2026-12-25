/* AlgoTrade Live — Real-Time & Replay Strategy Comparison Controller */

const LiveDashboard = (() => {
    let state = null;
    let equityMode = "equity"; // equity | return_pct | net_pnl | drawdown
    let durationTimer = null;

    function fmtDuration(sec) {
        const s = Math.max(0, Number(sec || 0));
        const m = Math.floor(s / 60);
        const r = s % 60;
        return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
    }

    function signalBadge(sig) {
        if (sig === "BUY") return '<span class="badge badge-green">BUY</span>';
        if (sig === "SELL") return '<span class="badge badge-red">SELL</span>';
        return '<span class="badge badge-blue">HOLD</span>';
    }

    function renderSnapshot(snap) {
        if (!snap) return;
        state = snap;

        // Summary KPIs
        const statusEl = document.getElementById("sumStatusBadge");
        if (statusEl) {
            statusEl.textContent = snap.status || "IDLE";
            statusEl.className = `badge ${snap.status === "RUNNING" ? "badge-green" : snap.status === "PAUSED" ? "badge-amber" : "badge-blue"}`;
        }

        const sum = snap.summary || {};
        const leaderEl = document.getElementById("sumLeader");
        const leaderRetEl = document.getElementById("sumLeaderRet");
        if (leaderEl) leaderEl.textContent = sum.leading_strategy || "N/A";
        if (leaderRetEl) leaderRetEl.textContent = sum.leading_return_pct != null ? `Return: ${AlgoTrade.formatPct(sum.leading_return_pct)}` : "Return: --";

        const ddEl = document.getElementById("sumLowestDd");
        const ddValEl = document.getElementById("sumLowestDdVal");
        if (ddEl) ddEl.textContent = sum.lowest_drawdown_strategy || "N/A";
        if (ddValEl) ddValEl.textContent = sum.lowest_drawdown_pct != null ? `Max DD: -${Number(sum.lowest_drawdown_pct).toFixed(2)}%` : "Max DD: --";

        const trEl = document.getElementById("sumTotalTrades");
        const warnEl = document.getElementById("sumSampleWarn");
        if (trEl) trEl.textContent = sum.total_simulated_trades ?? 0;
        if (warnEl) {
            warnEl.textContent = sum.insufficient_sample ? "Small sample (<5 trades/strategy)" : "Statistically active sample";
            warnEl.className = `kpi-sub ${sum.insufficient_sample ? "text-amber" : "text-green"}`;
        }

        const actEl = document.getElementById("sumActiveCount");
        if (actEl) actEl.textContent = sum.active_strategies_count ?? 0;

        const pxEl = document.getElementById("sumLatestPrice");
        const tsEl = document.getElementById("sumLatestTs");
        if (pxEl && snap.latest_price != null) pxEl.textContent = AlgoTrade.formatCurrency(snap.latest_price, "INR");
        if (tsEl && snap.latest_timestamp) tsEl.textContent = snap.latest_timestamp.slice(0, 19).replace("T", " ");

        const durEl = document.getElementById("sumDuration");
        if (durEl) durEl.textContent = fmtDuration(snap.duration_seconds);

        const exportBtn = document.getElementById("btnExportSession");
        if (exportBtn && snap.session?.id) {
            exportBtn.style.display = "inline-flex";
            exportBtn.href = `/api/export/session/${snap.session.id}`;
        }

        // Replay progress badge
        const rpBadge = document.getElementById("replayProgressBadge");
        if (rpBadge && snap.replay_status) {
            const rs = snap.replay_status;
            rpBadge.textContent = `${rs.cursor} / ${rs.total_candles} Candles (${rs.progress_pct}%)`;
        }

        renderLeaderboard(snap.leaderboard || []);
        renderEquityChart(snap);
        renderCandleChart(snap);
        renderBarChart(snap.leaderboard || []);
        renderActivityLog(snap.activity_log || []);
    }

    function renderLeaderboard(rows) {
        const tbody = document.getElementById("leaderboardBody");
        if (!tbody) return;
        if (!rows.length) {
            tbody.innerHTML = '<tr><td colspan="16" class="empty-state">No strategies active in current session.</td></tr>';
            return;
        }
        tbody.innerHTML = rows.map((r) => `
            <tr>
                <td class="mono"><strong>#${r.rank}</strong></td>
                <td>
                    <span style="display:inline-flex;align-items:center;gap:6px;">
                        <span style="width:9px;height:9px;border-radius:50%;background:${r.color_hex};"></span>
                        <strong>${r.display_name}</strong>
                    </span>
                    ${r.sample_warning ? '<span class="badge badge-amber" title="Fewer than 5 completed trades">Low N</span>' : ""}
                </td>
                <td title="${r.signal_explanation || ''}">${signalBadge(r.current_signal)}</td>
                <td><span class="badge ${r.position_status === 'FLAT' ? 'badge-blue' : 'badge-cyan'}">${r.position_status}</span></td>
                <td class="mono">${AlgoTrade.formatCurrency(r.initial_capital)}</td>
                <td class="mono">${AlgoTrade.formatCurrency(r.available_cash)}</td>
                <td class="mono">${AlgoTrade.formatCurrency(r.invested_amount)}</td>
                <td class="mono"><strong>${AlgoTrade.formatCurrency(r.current_portfolio_value)}</strong></td>
                <td class="mono ${r.realized_pnl >= 0 ? 'text-green' : 'text-red'}">${AlgoTrade.formatCurrency(r.realized_pnl)}</td>
                <td class="mono ${r.unrealized_pnl >= 0 ? 'text-green' : 'text-red'}">${AlgoTrade.formatCurrency(r.unrealized_pnl)}</td>
                <td class="mono ${r.net_pnl >= 0 ? 'text-green' : 'text-red'}">${AlgoTrade.formatCurrency(r.net_pnl)}</td>
                <td class="mono ${r.return_pct >= 0 ? 'text-green' : 'text-red'}"><strong>${AlgoTrade.formatPct(r.return_pct)}</strong></td>
                <td class="mono">${r.total_trades}</td>
                <td class="mono">${r.win_rate != null ? r.win_rate.toFixed(1) + '%' : 'N/A'}</td>
                <td class="mono text-red">-${Number(r.max_drawdown_pct).toFixed(2)}%</td>
                <td class="mono">${r.last_update ? r.last_update.slice(11, 19) : '--'}</td>
            </tr>
        `).join("");
    }

    function renderEquityChart(snap) {
        const container = document.getElementById("liveEquityChart");
        if (!container) return;
        const curves = snap.equity_curves || {};
        const traces = [];

        Object.entries(curves).forEach(([name, info]) => {
            const pts = info.points || [];
            if (!pts.length) return;
            const initCap = pts[0].total_equity || 100000;
            const yVals = pts.map((p) => {
                if (equityMode === "return_pct") return initCap > 0 ? ((p.total_equity - initCap) / initCap) * 100.0 : 0;
                if (equityMode === "net_pnl") return p.total_equity - initCap;
                if (equityMode === "drawdown") return -(p.drawdown_pct || 0);
                return p.total_equity;
            });
            traces.push({
                type: "scatter",
                mode: "lines",
                name: info.display_name,
                x: pts.map((p) => p.timestamp),
                y: yVals,
                line: { color: info.color_hex || "#3B82F6", width: 2.3 },
            });
        });

        const bh = snap.buy_hold_series || [];
        if (bh.length && equityMode !== "drawdown") {
            const bhInit = bh[0].equity || 100000;
            const bhY = bh.map((p) => {
                if (equityMode === "return_pct") return bhInit > 0 ? ((p.equity - bhInit) / bhInit) * 100.0 : 0;
                if (equityMode === "net_pnl") return p.equity - bhInit;
                return p.equity;
            });
            traces.push({
                type: "scatter",
                mode: "lines",
                name: "Buy & Hold Benchmark",
                x: bh.map((p) => p.timestamp),
                y: bhY,
                line: { color: "#94A3B8", width: 1.8, dash: "dash" },
            });
        }

        const yLabels = {
            equity: "Portfolio Equity (₹)",
            return_pct: "Return (%)",
            net_pnl: "Net Profit / Loss (₹)",
            drawdown: "Drawdown (%)",
        };

        Plotly.react(
            container,
            traces,
            {
                ...AlgoTrade.PLOTLY_LAYOUT_BASE,
                yaxis: { ...AlgoTrade.PLOTLY_LAYOUT_BASE.yaxis, title: yLabels[equityMode] || "Value" },
            },
            AlgoTrade.PLOTLY_CONFIG
        );
    }

    function renderCandleChart(snap) {
        const container = document.getElementById("liveCandleChart");
        if (!container) return;
        const candles = snap.candles || [];
        if (!candles.length) return;

        const traces = [
            {
                type: "candlestick",
                x: candles.map((c) => c.timestamp),
                open: candles.map((c) => c.open),
                high: candles.map((c) => c.high),
                low: candles.map((c) => c.low),
                close: candles.map((c) => c.close),
                name: snap.session?.symbol || "Price",
                increasing: { line: { color: "#10B981" } },
                decreasing: { line: { color: "#EF4444" } },
            },
        ];

        const selStrat = document.getElementById("markerStrategySelect")?.value;
        const markers = (snap.execution_markers && selStrat && snap.execution_markers[selStrat]) || [];
        const buys = markers.filter((m) => m.side === "BUY");
        const sells = markers.filter((m) => m.side === "SELL");

        if (buys.length) {
            traces.push({
                type: "scatter", mode: "markers", name: "BUY Fill",
                x: buys.map((m) => m.timestamp), y: buys.map((m) => m.price),
                marker: { symbol: "triangle-up", size: 11, color: "#10B981", line: { color: "#fff", width: 1 } },
            });
        }
        if (sells.length) {
            traces.push({
                type: "scatter", mode: "markers", name: "SELL Fill",
                x: sells.map((m) => m.timestamp), y: sells.map((m) => m.price),
                marker: { symbol: "triangle-down", size: 11, color: "#EF4444", line: { color: "#fff", width: 1 } },
            });
        }

        Plotly.react(
            container,
            traces,
            {
                ...AlgoTrade.PLOTLY_LAYOUT_BASE,
                xaxis: { ...AlgoTrade.PLOTLY_LAYOUT_BASE.xaxis, rangeslider: { visible: false } },
            },
            AlgoTrade.PLOTLY_CONFIG
        );
    }

    function renderBarChart(rows) {
        const container = document.getElementById("liveBarChart");
        if (!container || !rows.length) return;
        Plotly.react(
            container,
            [
                {
                    type: "bar",
                    name: "Net PnL (₹)",
                    x: rows.map((r) => r.display_name),
                    y: rows.map((r) => r.net_pnl),
                    marker: { color: rows.map((r) => (r.net_pnl >= 0 ? "#10B981" : "#EF4444")) },
                },
            ],
            AlgoTrade.PLOTLY_LAYOUT_BASE,
            AlgoTrade.PLOTLY_CONFIG
        );
    }

    function renderActivityLog(entries) {
        const box = document.getElementById("activityFeedBox");
        if (!box) return;
        const levelFilter = document.getElementById("logLevelFilter")?.value || "";
        const search = (document.getElementById("logSearch")?.value || "").trim().toLowerCase();

        const filtered = entries.filter((e) => {
            if (levelFilter && e.level !== levelFilter) return false;
            if (search && !`${e.message} ${e.strategy} ${e.symbol}`.toLowerCase().includes(search)) return false;
            return true;
        });

        if (!filtered.length) {
            box.innerHTML = '<div class="empty-state" style="padding:14px;">No activity events match current filter.</div>';
            return;
        }

        const badgeMap = {
            BUY: "badge-green",
            SELL: "badge-red",
            HOLD: "badge-blue",
            CONNECTION: "badge-cyan",
            WARNING: "badge-amber",
            ERROR: "badge-red",
            INFO: "badge-purple",
        };
        box.innerHTML = filtered.map((e) => `
            <div class="activity-row">
                <span class="text-muted">${e.timestamp}</span>
                <span class="badge ${badgeMap[e.level] || 'badge-blue'}">${e.level}</span>
                <span>${e.message}</span>
            </div>
        `).join("");
    }

    function init(opts = {}) {
        renderSnapshot(opts.initialSnapshot);

        const sock = AlgoTrade.getSocket();
        if (sock) {
            sock.on("strategy_comparison", (snap) => renderSnapshot(snap));
            sock.on("portfolio_update", (snap) => renderSnapshot(snap));
            sock.on("session_started", (snap) => renderSnapshot(snap));
            sock.on("session_paused", (snap) => renderSnapshot(snap));
            sock.on("session_stopped", (snap) => renderSnapshot(snap));
            sock.on("activity_log", () => {
                // Re-fetch or let strategy_comparison sync handle; keep responsive
            });
        }

        // Fallback periodic refresh every 2s while RUNNING so UI never stalls even if WS drops
        if (durationTimer) clearInterval(durationTimer);
        durationTimer = setInterval(() => {
            if (state && state.status === "RUNNING") {
                const sortBy = document.getElementById("lbSortSelect")?.value || "return_pct";
                AlgoTrade.apiFetch(`/api/sessions/state?sort_by=${sortBy}`).then(renderSnapshot).catch(() => {});
            }
        }, 2000);

        // Start Session
        const startBtn = document.getElementById("btnStartLive");
        if (startBtn) {
            startBtn.addEventListener("click", async () => {
                const strategies = Array.from(document.querySelectorAll(".lc-strat-cb:checked")).map((c) => c.value);
                if (!strategies.length) {
                    AlgoTrade.showToast("Select at least one trading strategy.", "warning");
                    return;
                }
                startBtn.disabled = true;
                try {
                    const payload = {
                        symbol: document.getElementById("lcSymbol").value,
                        exchange: document.getElementById("lcExchange").value,
                        timeframe: document.getElementById("lcTimeframe").value,
                        execution_mode: document.getElementById("lcExecMode")?.value || opts.defaultMode || "REPLAY",
                        simulation_mode: document.getElementById("lcSimMode")?.value || "INTRADAY",
                        initial_capital_per_strategy: Number(document.getElementById("lcCapital").value),
                        capital_allocation_pct: Number(document.getElementById("lcAlloc")?.value || 20),
                        stop_loss_pct: Number(document.getElementById("lcSl")?.value || 2),
                        take_profit_pct: Number(document.getElementById("lcTp")?.value || 5),
                        fee_pct: Number(document.getElementById("lcFee")?.value || 0.1),
                        slippage_pct: Number(document.getElementById("lcSlip")?.value || 0.05),
                        replay_speed: Number(document.getElementById("replaySpeedSelect")?.value || 10),
                        strategies,
                    };
                    const res = await AlgoTrade.apiFetch("/api/sessions/start", { method: "POST", body: payload });
                    renderSnapshot(res);
                    AlgoTrade.showToast(`Started ${payload.execution_mode} comparison session.`, "success");
                } catch (err) {
                    AlgoTrade.showToast(err.message, "error");
                } finally {
                    startBtn.disabled = false;
                }
            });
        }

        document.getElementById("btnPause")?.addEventListener("click", async () => {
            const res = await AlgoTrade.apiFetch("/api/sessions/pause", { method: "POST" });
            renderSnapshot(res);
        });
        document.getElementById("btnResume")?.addEventListener("click", async () => {
            const res = await AlgoTrade.apiFetch("/api/sessions/resume", { method: "POST" });
            renderSnapshot(res);
        });
        document.getElementById("btnStop")?.addEventListener("click", async () => {
            const res = await AlgoTrade.apiFetch("/api/sessions/stop", { method: "POST" });
            renderSnapshot(res);
            AlgoTrade.showToast("Session stopped and persisted to SQLite.", "success");
        });
        document.getElementById("btnResetSession")?.addEventListener("click", () => {
            AlgoTrade.showConfirm("Reset Active Session?", "Stop the current comparison session and reset the view?", async () => {
                const res = await AlgoTrade.apiFetch("/api/sessions/stop", { method: "POST" });
                renderSnapshot(res);
            });
        });

        // Replay specific controls
        document.getElementById("replaySpeedSelect")?.addEventListener("change", async (e) => {
            if (!state || state.execution_mode !== "REPLAY" || state.status === "IDLE") return;
            const res = await AlgoTrade.apiFetch("/api/replay/control", {
                method: "POST",
                body: { action: "speed", speed: Number(e.target.value) },
            });
            renderSnapshot(res);
        });
        document.getElementById("btnStepCandle")?.addEventListener("click", async () => {
            try {
                const res = await AlgoTrade.apiFetch("/api/replay/control", { method: "POST", body: { action: "step" } });
                renderSnapshot(res);
            } catch (err) {
                AlgoTrade.showToast(err.message, "warning");
            }
        });
        document.getElementById("btnRestartReplay")?.addEventListener("click", async () => {
            try {
                const res = await AlgoTrade.apiFetch("/api/replay/control", { method: "POST", body: { action: "restart" } });
                renderSnapshot(res);
            } catch (err) {
                AlgoTrade.showToast(err.message, "warning");
            }
        });

        // Leaderboard sort & Equity Y-axis mode switch
        document.getElementById("lbSortSelect")?.addEventListener("change", async (e) => {
            const res = await AlgoTrade.apiFetch(`/api/sessions/state?sort_by=${e.target.value}`);
            renderSnapshot(res);
        });
        document.querySelectorAll(".eq-mode-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(".eq-mode-btn").forEach((b) => b.classList.replace("btn-primary", "btn-secondary"));
                btn.classList.replace("btn-secondary", "btn-primary");
                equityMode = btn.dataset.mode;
                if (state) renderEquityChart(state);
            });
        });
        document.getElementById("markerStrategySelect")?.addEventListener("change", () => {
            if (state) renderCandleChart(state);
        });
        document.getElementById("logLevelFilter")?.addEventListener("change", () => {
            if (state) renderActivityLog(state.activity_log || []);
        });
        document.getElementById("logSearch")?.addEventListener("input", () => {
            if (state) renderActivityLog(state.activity_log || []);
        });
    }

    return { init };
})();
