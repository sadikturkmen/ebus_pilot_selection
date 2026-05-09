from __future__ import annotations

import shutil
import subprocess
import textwrap
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


PALETTE = {
    "bg": "#0A1929",
    "panel": "#112233",
    "amber": "#FFB300",
    "teal": "#20B2AA",
    "green": "#2ECC71",
    "orange": "#F39C12",
    "dark_orange": "#E67E22",
    "text": "#FFFFFF",
    "muted": "#BDC3C7",
}


def create_report_assets(scores: pd.DataFrame, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = scores[scores["data_status"] == "ok"].copy().sort_values("pilot_score", ascending=False)
    if candidates.empty:
        raise ValueError("No scored candidates available for report generation")
    plot_score_ranking(candidates, output_dir / "pilot_score_ranking.png")
    plot_distance_slope_bubble(candidates, output_dir / "pilot_distance_slope_demand_bubble.png")
    plot_criteria_heatmap(candidates, output_dir / "pilot_criteria_heatmap.png")
    plot_stop_counts(candidates, output_dir / "pilot_stop_counts.png")
    plot_dashboard(candidates, output_dir / "pilot_selection_dashboard.png")
    html_path = output_dir / "ebus_pilot_strategy_slide.html"
    write_strategy_slide(candidates, html_path)
    render_html_with_chromium(html_path, output_dir / "ebus_pilot_strategy_slide.png", output_dir / "ebus_pilot_strategy_slide.pdf")


def plot_elevation_profiles(segments: pd.DataFrame, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    if segments.empty:
        return
    group_key = "route_id" if "route_id" in segments.columns else "shape_id"
    for key, group in segments.groupby(group_key):
        group = group.sort_values(["shape_id", "segment_index"] if "segment_index" in group.columns else ["shape_id"])
        distance = pd.concat([group["start_distance_m"], group["end_distance_m"].tail(1)], ignore_index=True) / 1000
        elevation = pd.concat([group["start_elevation_m"], group["end_elevation_m"].tail(1)], ignore_index=True)
        fig, ax = plt.subplots(figsize=(9, 4.8))
        ax.plot(distance, elevation, color=PALETTE["teal"], linewidth=2.2)
        ax.fill_between(distance, elevation, elevation.min(), color=PALETTE["teal"], alpha=0.16)
        title = str(key)
        if "route_short_name" in group.columns:
            title = f"{group['route_short_name'].iloc[0]} - {key}"
        ax.set_title(f"Elevation Profile: {title}")
        ax.set_xlabel("Distance (km)")
        ax.set_ylabel("Elevation (m)")
        ax.grid(True, alpha=0.25)
        fig.tight_layout()
        fig.savefig(output_dir / f"{_safe_filename(str(key))}.png", dpi=150, bbox_inches="tight")
        plt.close(fig)


def plot_score_ranking(candidates: pd.DataFrame, output_path: Path) -> None:
    ranked = candidates.sort_values("pilot_score")
    fig, ax = plt.subplots(figsize=(10.5, 7))
    colors = [PALETTE["green"] if line == ranked.iloc[-1]["line_name"] else "#8abf69" for line in ranked["line_name"]]
    ax.barh(ranked["line_name"], ranked["pilot_score"], color=colors)
    ax.set_title("E-Bus Pilot Uygunluk Skoru", fontsize=16)
    ax.set_xlabel("Skor (0-100)")
    ax.set_xlim(0, 100)
    ax.grid(axis="x", alpha=0.25)
    for i, row in enumerate(ranked.itertuples()):
        ax.text(row.pilot_score + 1, i, f"{row.pilot_score:.1f}", va="center", fontsize=10, fontweight="bold")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def plot_distance_slope_bubble(candidates: pd.DataFrame, output_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(11, 7))
    demand = candidates["avg_daily_passenger_202409"].fillna(0)
    size = 90 + (demand / demand.max()) * 900 if demand.max() else 250
    scatter = ax.scatter(
        candidates["distance_km_bidirectional_stop_shape"],
        candidates["avg_positive_grade_percent_mean_directions"],
        s=size,
        c=candidates["pilot_score"],
        cmap="YlGn",
        edgecolor="#111827",
        linewidth=0.8,
        alpha=0.82,
    )
    for _, row in candidates.iterrows():
        ax.annotate(row["line_name"], (row["distance_km_bidirectional_stop_shape"], row["avg_positive_grade_percent_mean_directions"]), xytext=(5, 4), textcoords="offset points", fontsize=9)
    ax.set_title("Mesafe - Eğim - Yolcu Yoğunluğu", fontsize=16)
    ax.set_xlabel("İki yön toplam mesafe (km) - az daha iyi")
    ax.set_ylabel("Ortalama pozitif eğim (%) - düşük daha iyi")
    ax.grid(True, alpha=0.25)
    fig.colorbar(scatter, ax=ax, label="Pilot skoru")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def plot_criteria_heatmap(candidates: pd.DataFrame, output_path: Path) -> None:
    heat = candidates.sort_values("pilot_score", ascending=False).set_index("line_name")[
        ["demand_score", "distance_score", "slope_score", "stop_score"]
    ]
    labels = ["Yolcu\nyoğunluğu", "Kısa\nmesafe", "Düşük\neğim", "Durak\nkapsamı"]
    fig, ax = plt.subplots(figsize=(9.5, 7))
    image = ax.imshow(heat.to_numpy(), aspect="auto", cmap="YlGn", vmin=0, vmax=100)
    ax.set_title("Kriter Bazlı Uygunluk Isı Haritası", fontsize=16)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels)
    ax.set_yticks(range(len(heat.index)))
    ax.set_yticklabels(heat.index)
    for i in range(heat.shape[0]):
        for j in range(heat.shape[1]):
            ax.text(j, i, f"{heat.iloc[i, j]:.0f}", ha="center", va="center", fontsize=9)
    fig.colorbar(image, ax=ax, label="Kriter skoru (0-100)")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def plot_stop_counts(candidates: pd.DataFrame, output_path: Path) -> None:
    sorted_rows = candidates.sort_values("unique_stop_count_approx")
    fig, ax = plt.subplots(figsize=(10.5, 6.5))
    ax.barh(sorted_rows["line_name"], sorted_rows["unique_stop_count_approx"], color="#4f86c6")
    ax.set_title("Hat Bazında Yaklaşık Tekil Durak Sayısı", fontsize=16)
    ax.set_xlabel("Yaklaşık tekil durak sayısı")
    ax.grid(axis="x", alpha=0.25)
    for i, value in enumerate(sorted_rows["unique_stop_count_approx"]):
        ax.text(value + 1, i, f"{value:.0f}", va="center", fontsize=10, fontweight="bold")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def plot_dashboard(candidates: pd.DataFrame, output_path: Path) -> None:
    fig = plt.figure(figsize=(17, 12))
    gs = fig.add_gridspec(2, 2, hspace=0.34, wspace=0.24)
    fig.suptitle("İstanbul E-Bus Pilot Hat Seçimi - Karar Destek Görselleri", fontsize=20)
    top = candidates.sort_values("pilot_score", ascending=False).head(10)
    ax1 = fig.add_subplot(gs[0, 0])
    ranked = top.sort_values("pilot_score")
    ax1.barh(ranked["line_name"], ranked["pilot_score"], color="#8abf69")
    ax1.set_title("1) Pilot Skoru Sıralaması")
    ax1.set_xlim(0, 100)
    ax1.grid(axis="x", alpha=0.25)
    for i, row in enumerate(ranked.itertuples()):
        ax1.text(row.pilot_score + 1, i, f"{row.pilot_score:.1f}", va="center", fontsize=9, fontweight="bold")

    ax2 = fig.add_subplot(gs[0, 1])
    demand = candidates["avg_daily_passenger_202409"].fillna(0)
    scatter = ax2.scatter(
        candidates["distance_km_bidirectional_stop_shape"],
        candidates["avg_positive_grade_percent_mean_directions"],
        s=90 + (demand / demand.max()) * 850 if demand.max() else 250,
        c=candidates["pilot_score"],
        cmap="YlGn",
        edgecolor="#111827",
        alpha=0.82,
    )
    for _, row in candidates.iterrows():
        ax2.annotate(row["line_name"], (row["distance_km_bidirectional_stop_shape"], row["avg_positive_grade_percent_mean_directions"]), fontsize=8)
    ax2.set_title("2) Mesafe x Eğim x Yolcu")
    ax2.set_xlabel("Mesafe km")
    ax2.set_ylabel("Ortalama pozitif eğim %")
    ax2.grid(True, alpha=0.25)
    fig.colorbar(scatter, ax=ax2, fraction=0.046, pad=0.04)

    ax3 = fig.add_subplot(gs[1, 0])
    heat = top.set_index("line_name")[["demand_score", "distance_score", "slope_score", "stop_score"]]
    image = ax3.imshow(heat.to_numpy(), aspect="auto", cmap="YlGn", vmin=0, vmax=100)
    ax3.set_title("3) Kriter Skorları (Top 10)")
    ax3.set_xticks(range(4))
    ax3.set_xticklabels(["Yolcu\nyoğunluğu", "Kısa\nmesafe", "Düşük\neğim", "Durak\nkapsamı"])
    ax3.set_yticks(range(len(heat.index)))
    ax3.set_yticklabels(heat.index)
    for i in range(heat.shape[0]):
        for j in range(heat.shape[1]):
            ax3.text(j, i, f"{heat.iloc[i, j]:.0f}", ha="center", va="center", fontsize=8)
    fig.colorbar(image, ax=ax3, fraction=0.046, pad=0.04)

    ax4 = fig.add_subplot(gs[1, 1])
    ax4.axis("off")
    best = candidates.iloc[0]
    text = f"""
    Önerilen pilot hat: {best['line_name']}
    {best['line_description']}

    Neden?
    • Günlük ortalama yolcu: {best['avg_daily_passenger_202409']:.1f} kişi.
    • İki yön toplam mesafe: {best['distance_km_bidirectional_stop_shape']:.1f} km.
    • Ortalama pozitif eğim: %{best['avg_positive_grade_percent_mean_directions']:.2f}.
    • Yaklaşık tekil durak: {best['unique_stop_count_approx']:.0f}.

    Skor ağırlıkları:
    Yolcu %40 | Mesafe %30 | Eğim %20 | Durak %10
    """
    ax4.text(0.02, 0.95, textwrap.dedent(text).strip(), va="top", fontsize=13, linespacing=1.45)
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def write_strategy_slide(candidates: pd.DataFrame, output_path: Path) -> None:
    best = candidates.iloc[0]
    html = f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><title>İstanbul E-Bus Pilot Hat Stratejisi</title>
<style>
@page {{ size: 16in 9in; margin: 0; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; overflow: hidden; background: {PALETTE['bg']}; color: white; font-family: Inter, Segoe UI, Arial, sans-serif; }}
.slide {{ width: 1920px; height: 1080px; padding: 36px 64px 32px; background: radial-gradient(circle at 82% 10%, rgba(32,178,170,.16), transparent 24%), {PALETTE['bg']}; }}
.top {{ border-top: 7px solid {PALETTE['amber']}; padding-top: 18px; display: flex; justify-content: space-between; }}
.eyebrow {{ color: {PALETTE['amber']}; font-size: 22px; font-weight: 800; text-transform: uppercase; }}
h1 {{ font-size: 54px; line-height: 1.05; max-width: 1080px; margin: 12px 0 0; }}
.note {{ color: {PALETTE['muted']}; font-size: 22px; max-width: 560px; text-align: right; margin-top: 66px; }}
.grid {{ display: grid; grid-template-columns: 1.02fr 1fr; gap: 28px; margin-top: 24px; }}
.panel {{ background: #112233; border: 1px solid rgba(189,195,199,.2); border-radius: 8px; padding: 24px 30px; height: 690px; }}
h2 {{ font-size: 28px; margin: 0 0 22px; }}
.badge {{ color: #2ECC71; background: #06402B; padding: 7px 10px; border-radius: 18px; font-size: 18px; margin-right: 12px; }}
.callout {{ display: grid; grid-template-columns: 1fr 210px; padding: 20px 24px; border-radius: 8px; border: 1px solid rgba(255,179,0,.24); background: rgba(10,25,41,.58); align-items: center; }}
.code {{ color: {PALETTE['amber']}; font-size: 60px; font-weight: 900; }}
.route {{ color: {PALETTE['muted']}; font-size: 22px; }}
.score {{ height: 144px; border-radius: 50%; display: grid; place-items: center; background: radial-gradient(circle at center, #112233 0 58%, transparent 59%), conic-gradient(#2ECC71 0 300deg, rgba(189,195,199,.16) 300deg 360deg); }}
.score strong {{ font-size: 38px; display: block; }}
.kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-top: 14px; }}
.kpi {{ min-height: 112px; padding: 16px 18px; border: 1px solid rgba(189,195,199,.2); border-top: 5px solid var(--accent); border-radius: 8px; background: rgba(10,25,41,.48); }}
.kpi span {{ color: {PALETTE['muted']}; font-size: 16px; }}
.kpi b {{ display: block; font-size: 30px; margin-top: 8px; }}
.split {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-top: 14px; }}
.mini {{ border: 1px solid rgba(189,195,199,.2); border-radius: 8px; padding: 18px 20px; min-height: 162px; }}
.barrow {{ display: grid; grid-template-columns: 54px 1fr 48px; gap: 10px; align-items: center; margin: 9px 0; }}
.track {{ height: 14px; border-radius: 14px; background: rgba(189,195,199,.15); overflow: hidden; }}
.bar {{ height: 100%; background: linear-gradient(90deg,#20B2AA,#2ECC71); border-radius: 14px; }}
.phase {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }}
.card {{ min-height: 228px; padding: 22px 24px; border-radius: 8px; border: 1px solid rgba(189,195,199,.2); border-top: 6px solid var(--accent); background: rgba(10,25,41,.48); }}
.card h3 {{ font-size: 28px; margin: 10px 0 14px; }}
.card p {{ color: {PALETTE['muted']}; font-size: 18px; line-height: 1.32; }}
.road {{ margin-top: 16px; padding: 22px 24px; border: 1px solid rgba(189,195,199,.2); border-radius: 8px; }}
.line {{ height: 58px; border-radius: 58px; background: linear-gradient(90deg,#2ECC71 0 44%,#FFB300 44% 58%,#20B2AA 58% 100%); color: #06111f; display: flex; align-items: center; justify-content: space-around; font-weight: 900; }}
.decision {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 16px; }}
.decision div {{ padding: 12px 14px; border: 1px solid rgba(189,195,199,.2); border-radius: 8px; color: {PALETTE['muted']}; font-size: 15px; }}
</style></head>
<body><main class="slide">
<section class="top"><div><div class="eyebrow">İstanbul E-Bus Dönüşüm Stratejisi</div><h1>Önce kanıtlanabilir pilot, sonra teknolojiye göre ölçekleme</h1></div><div class="note">Pilot seçiminde talep, kısa mesafe, eğim ve durak kapsamı birlikte değerlendirildi.</div></section>
<section class="grid">
<div class="panel"><h2><span class="badge">Faz 1</span>Pilot hattı belirleme</h2><div class="callout"><div><div class="code">{best['line_name']}</div><div class="route">{best['line_description']}</div></div><div class="score"><div><strong>{best['pilot_score']:.1f}</strong><span>Pilot skoru<br>0-100</span></div></div></div>
<div class="kpis"><div class="kpi" style="--accent:#20B2AA"><span>Günlük ortalama yolcu</span><b>{best['avg_daily_passenger_202409']:.1f}</b><span>adaylar içinde en yüksek</span></div><div class="kpi" style="--accent:#2ECC71"><span>İki yön toplam mesafe</span><b>{best['distance_km_bidirectional_stop_shape']:.1f} km</b><span>pilot için yönetilebilir</span></div><div class="kpi" style="--accent:#2ECC71"><span>Ortalama pozitif eğim</span><b>%{best['avg_positive_grade_percent_mean_directions']:.2f}</b><span>orta bant</span></div><div class="kpi" style="--accent:#20B2AA"><span>Yaklaşık tekil durak</span><b>{best['unique_stop_count_approx']:.0f}</b><span>erişim ve görünürlük güçlü</span></div></div>
<div class="split"><div class="mini"><b>Pilot skoru sıralaması</b>{_ranking_rows(candidates.head(4))}</div><div class="mini"><b>Kriter kanıtı: {best['line_name']}</b><p>Talep 100 | Mesafe {best['distance_score']:.0f} | Eğim {best['slope_score']:.0f} | Durak {best['stop_score']:.0f}</p><p>Ağırlıklar: %40 / %30 / %20 / %10</p></div></div></div>
<div class="panel"><h2><span class="badge">Faz 2</span>Kapsamlaştırma modeli</h2><div class="phase"><div class="card" style="--accent:#2ECC71"><b>KISA VE ORTA MESAFE</b><h3>E-Bus ölçekleme</h3><p>MR42 pilotu ile şarj planı, operasyon güvenilirliği ve bakım modeli kanıtlanır. Benzer kısa/orta mesafeli hatlarda bataryalı e-bus kullanımı genişletilir.</p></div><div class="card" style="--accent:#20B2AA"><b>UZUN MESAFE VE YÜKSEK ÇEVRİM</b><h3>Hidrojen otobüsleri</h3><p>Teknoloji olgunlaştıkça uzun mesafeli, yoğun çevrimli ve şarj penceresi kısıtlı hatlarda hidrojen yakıt hücreli otobüsler devreye alınır.</p></div></div>
<div class="road"><div style="display:flex;justify-content:space-between;color:#BDC3C7;margin-bottom:12px"><span>Kısa mesafe / sık şarj olanağı</span><span>Uzun mesafe / yüksek menzil ihtiyacı</span></div><div class="line"><span>Bataryalı E-Bus</span><span>Hidrojen Yakıt Hücreli</span></div></div>
<div class="decision"><div><b>1. Kanıt</b><br>MR42 ile saha verisi, tüketim ve şarj davranışı doğrulanır.</div><div><b>2. Şablon</b><br>Kısa mesafe, düşük eğim, yeterli talep kriteriyle yeni e-bus hatları seçilir.</div><div><b>3. Genişleme</b><br>Uzun menzil gerektiren hatlar hidrojen teknolojisiyle kapsanır.</div></div></div>
</section></main></body></html>"""
    output_path.write_text(html, encoding="utf-8")


def render_html_with_chromium(html_path: Path, png_path: Path, pdf_path: Path | None = None) -> None:
    chromium = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if not chromium:
        return
    url = f"file://{html_path.resolve()}"
    subprocess.run(
        [chromium, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars", "--window-size=1920,1080", f"--screenshot={png_path.resolve()}", url],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if pdf_path:
        subprocess.run(
            [chromium, "--headless", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer", f"--print-to-pdf={pdf_path.resolve()}", url],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _ranking_rows(candidates: pd.DataFrame) -> str:
    rows = []
    for _, row in candidates.iterrows():
        width = max(min(float(row["pilot_score"]), 100), 0)
        rows.append(
            f'<div class="barrow"><span>{row["line_name"]}</span><div class="track"><div class="bar" style="width:{width}%"></div></div><b>{row["pilot_score"]:.1f}</b></div>'
        )
    return "".join(rows)


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return cleaned.strip("._") or "profile"
