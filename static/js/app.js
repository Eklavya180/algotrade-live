/* AlgoTrade Live Shared Utilities & WebSocket Client */

const AlgoTrade = (() => {
    const PLOTLY_CONFIG = {
        responsive: true,
        displaylogo: false,
        modeBarButtonsToRemove: ["lasso2d", "select2d"],
    };

    const PLOTLY_LAYOUT_BASE = {
        paper_bgcolor: "#111B2B",
        plot_bgcolor: "#080D16",
        font: { color: "#F8FAFC", family: "Inter, sans-serif", size: 12 },
        xaxis: { gridcolor: "#1B283D", linecolor: "#243247", zerolinecolor: "#243247" },
        yaxis: { gridcolor: "#1B283D", linecolor: "#243247", zerolinecolor: "#243247" },
        margin: { l: 58, r: 20, t: 32, b: 40 },
        legend: {
            bgcolor: "rgba(17, 27, 43, 0.85)",
            bordercolor: "#243247",
            borderwidth: 1,
            orientation: "h",
            y: 1.07,
        },
        uirevision: "preserve-zoom",
    };

    let socketInstance = null;

    function getSocket() {
        if (!socketInstance && typeof io !== "undefined") {
            socketInstance = io({ transports: ["websocket", "polling"] });
        }
        return socketInstance;
    }

    function formatCurrency(val, currency = "INR") {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
        const num = Number(val);
        const sym = currency === "USD" ? "$" : "₹";
        const sign = num < 0 ? "-" : "";
        return `${sign}${sym}${Math.abs(num).toLocaleString("en-IN", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        })}`;
    }

    function formatPct(val) {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
        const num = Number(val);
        return `${num > 0 ? "+" : ""}${num.toFixed(2)}%`;
    }

    function formatNum(val, decimals = 2) {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
        return Number(val).toLocaleString("en-IN", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        });
    }

    function showToast(message, type = "info") {
        const container = document.getElementById("toastContainer");
        if (!container) return;
        const el = document.createElement("div");
        el.className = `toast ${type}`;
        el.textContent = message;
        container.appendChild(el);
        setTimeout(() => el.remove(), 4200);
    }

    let confirmCallback = null;
    function showConfirm(title, message, onConfirm) {
        const modal = document.getElementById("confirmModal");
        if (!modal) return;
        document.getElementById("confirmTitle").textContent = title;
        document.getElementById("confirmMessage").textContent = message;
        confirmCallback = onConfirm;
        modal.classList.add("open");
    }

    function closeConfirm() {
        const modal = document.getElementById("confirmModal");
        if (modal) modal.classList.remove("open");
        confirmCallback = null;
    }

    async function apiFetch(url, options = {}) {
        const opts = { ...options };
        if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
            opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
            opts.body = JSON.stringify(opts.body);
        }
        const resp = await fetch(url, opts);
        let data = {};
        try {
            data = await resp.json();
        } catch (err) {
            data = { status: "error", message: `Server returned HTTP ${resp.status}` };
        }
        if (!resp.ok) {
            const error = new Error(data.message || `Request failed (${resp.status})`);
            error.status = resp.status;
            error.data = data;
            throw error;
        }
        return data;
    }

    function updateTopbarBadges(health) {
        if (!health) return;
        const dot = document.getElementById("growwDot");
        const txt = document.getElementById("growwStatusText");
        const mktEl = document.getElementById("marketSessionText");

        const gState = health.groww?.state || health.feed?.state || "Disconnected";
        if (txt) txt.textContent = `Groww: ${gState}`;
        if (dot) {
            dot.classList.remove("warn", "offline");
            if (gState === "Connected") {
                // green
            } else if (gState === "Market Closed" || gState === "Authentication Required") {
                dot.classList.add("warn");
            } else {
                dot.classList.add("offline");
            }
        }
        if (mktEl && health.market_status) {
            mktEl.textContent = health.market_status.is_open ? "NSE/BSE Open" : "Market Closed";
        }
    }

    function initShell() {
        const shell = document.getElementById("appShell");
        const toggleBtn = document.getElementById("sidebarToggleBtn");
        if (toggleBtn && shell) {
            toggleBtn.addEventListener("click", () => {
                if (window.innerWidth <= 768) {
                    shell.classList.toggle("mobile-sidebar-open");
                } else {
                    shell.classList.toggle("sidebar-collapsed");
                    localStorage.setItem(
                        "algotrade_sidebar_collapsed",
                        shell.classList.contains("sidebar-collapsed") ? "1" : "0"
                    );
                }
                setTimeout(() => window.dispatchEvent(new Event("resize")), 220);
            });
            if (window.innerWidth > 768 && localStorage.getItem("algotrade_sidebar_collapsed") === "1") {
                shell.classList.add("sidebar-collapsed");
            }
        }

        // Live Indian Standard Time (Asia/Kolkata) Clock
        const clockEl = document.getElementById("topbarClock");
        if (clockEl) {
            const tick = () => {
                const now = new Date();
                clockEl.textContent =
                    now.toLocaleTimeString("en-IN", {
                        timeZone: "Asia/Kolkata",
                        hour: "2-digit",
                        minute: "2-digit",
                        second: "2-digit",
                        hour12: false,
                    }) + " IST";
            };
            tick();
            setInterval(tick, 1000);
        }

        apiFetch("/api/health").then(updateTopbarBadges).catch(() => {});

        const sock = getSocket();
        if (sock) {
            sock.on("market_tick", (tick) => {
                const pxEl = document.getElementById("topbarLatestPrice");
                if (pxEl && tick?.price !== undefined) {
                    pxEl.textContent = `${tick.symbol}: ₹${Number(tick.price).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
                }
            });
            sock.on("connection_status", (status) => {
                updateTopbarBadges({ groww: status, market_status: status.market_status });
            });
        }

        const cancelBtn = document.getElementById("confirmCancelBtn");
        const okBtn = document.getElementById("confirmOkBtn");
        if (cancelBtn) cancelBtn.addEventListener("click", closeConfirm);
        if (okBtn) {
            okBtn.addEventListener("click", async () => {
                const cb = confirmCallback;
                closeConfirm();
                if (cb) await cb();
            });
        }
    }

    document.addEventListener("DOMContentLoaded", initShell);

    return {
        PLOTLY_CONFIG,
        PLOTLY_LAYOUT_BASE,
        getSocket,
        formatCurrency,
        formatPct,
        formatNum,
        showToast,
        showConfirm,
        apiFetch,
    };
})();
