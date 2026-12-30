from __future__ import annotations

import html
import os
from pathlib import Path

import numpy as np
from PIL import Image


def save_rgb_png(rgb, output_path):
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(rgb, dtype=np.float32)
    array = np.nan_to_num(array, nan=0.0, posinf=1.0, neginf=0.0)
    Image.fromarray((np.clip(array, 0.0, 1.0) * 255).astype(np.uint8)).save(output_path)
    return output_path


def write_phase_dashboard(
    output_path,
    *,
    scene_id,
    source_label,
    phase_images,
    selection_reason,
    tidal_summary=None,
):
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    def _format_metric_value(value, suffix="", precision=2):
        if value is None:
            return "N/A"
        if isinstance(value, bool):
            return "yes" if value else "no"
        if isinstance(value, (int, float, np.integer, np.floating)):
            if not np.isfinite(float(value)):
                return "N/A"
            text = f"{float(value):.{precision}f}"
            return f"{text}{suffix}"
        text = str(value)
        return html.escape(text) if text else "N/A"

    def _tidal_metric_definitions(summary):
        summary = summary or {}
        if not summary:
            return []
        return [
            ("Target water level", _format_metric_value(summary.get("target_tide_level_m"), " m")),
            ("Reference water level", _format_metric_value(summary.get("reference_tide_level_m"), " m")),
            ("Water-level difference", _format_metric_value(summary.get("tide_delta_abs_m"), " m")),
            ("Datum shift", _format_metric_value(summary.get("datum_tide_delta_m"), " m")),
            ("Mean shoreline shift", _format_metric_value(summary.get("mean_abs_shift_m"), " m")),
            ("Maximum shoreline shift", _format_metric_value(summary.get("max_abs_shift_m"), " m")),
            ("Mean local slope", _format_metric_value(summary.get("mean_local_slope_percent"), "%")),
            ("Points shifted", _format_metric_value(summary.get("points_shifted"), precision=0)),
            ("Points skipped", _format_metric_value(summary.get("points_skipped"), precision=0)),
            ("Points capped at maximum shift", _format_metric_value(summary.get("points_clipped_to_max_shift"), precision=0)),
        ]

    def _render_metric_grid(metrics, class_name="metrics"):
        if not metrics:
            return ""
        metric_items = "\n".join(
            f"""
            <div class="metric">
              <span class="metric__label">{html.escape(label)}</span>
              <strong>{value}</strong>
            </div>
            """
            for label, value in metrics
        )
        return f"""
      <div class="{html.escape(class_name)}">
        {metric_items}
      </div>
        """

    def _render_tidal_summary(summary):
        summary = summary or {}
        if not summary:
            return ""
        source_bits = [
            ("Method", summary.get("tide_method")),
            ("Target source", summary.get("target_tide_source")),
            ("Reference source", summary.get("reference_tide_source")),
            ("Quality", summary.get("target_tide_source_quality")),
            ("Datum", summary.get("target_tide_reference_datum")),
        ]
        source_text = " | ".join(
            f"{label}: {value}"
            for label, value in source_bits
            if value not in (None, "")
        )
        warning = summary.get("warning") or summary.get("target_tide_warning") or summary.get("reference_tide_warning")
        warning_html = (
            f'<p class="tidal__warning">{html.escape(str(warning))}</p>'
            if warning
            else ""
        )
        return f"""
    <section class="tidal" aria-label="Tidal calculation summary">
      <div class="tidal__header">
        <span class="hero__eyebrow">Tidal correction summary</span>
        <h2>Tidal correction details</h2>
        <p>{html.escape(source_text) if source_text else "Tide metadata unavailable."}</p>
      </div>
      {warning_html}
    </section>
        """

    tidal_summary_html = _render_tidal_summary(tidal_summary)

    cards = []
    for phase in phase_images:
        image_path = Path(phase["path"])
        relative_path = Path(os.path.relpath(image_path, output_path.parent)).as_posix()
        phase_number = int(phase["number"])
        phase_title_escaped = html.escape(str(phase["title"]))
        phase_desc = str(phase.get("description") or "").strip()
        phase_desc_html = f"<p>{html.escape(phase_desc)}</p>" if phase_desc else ""
        phase_metrics = phase.get("metrics") or []
        if not phase_metrics and phase_number == 4:
            phase_metrics = _tidal_metric_definitions(tidal_summary)
        phase_metrics_html = _render_metric_grid(phase_metrics, "metrics metrics--card")
        cards.append(
            f"""
            <article class="card" data-image="{html.escape(relative_path)}" data-title="{phase_title_escaped}">
              <div class="card__media">
                <img src="{html.escape(relative_path)}"
                     alt="{phase_title_escaped}"
                     loading="lazy" />
              </div>
              <div class="card__body">
                <span class="card__phase">Phase {phase_number} / 4</span>
                <h2>{phase_title_escaped}</h2>
                {phase_desc_html}
                {phase_metrics_html}
              </div>
            </article>
            """
        )

    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Shoreline Pipeline — {html.escape(str(scene_id))}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,400;14..32,500;14..32,600;14..32,700&family=Newsreader:opsz,wght@64..96,400;64..96,500;64..96,600&display=swap" rel="stylesheet">
  <style>
    :root {{
      --surface-0: #fafaf7;
      --surface-1: #ffffff;
      --surface-2: #f3f2ed;
      --ink: #1b1b17;
      --ink-dim: #5a5950;
      --ink-faint: #9a998f;
      --border: #dedcd2;
      --accent: #0d7982;
      --accent-glow: rgba(13, 121, 130, .12);
      --warn: #d95a34;
      --radius: 12px;
      --radius-sm: 8px;
    }}

    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}

    body {{
      font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
      color: var(--ink);
      background: var(--surface-0);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}

    /* ── Header ─────────────────────────────────────────── */
    .hero {{
      padding: 48px 5vw 32px;
      border-bottom: 1px solid var(--border);
      background: linear-gradient(180deg, #f6fafb 0%, var(--surface-0) 100%);
    }}

    .hero__eyebrow {{
      display: inline-block;
      font-size: .72rem;
      font-weight: 700;
      letter-spacing: .16em;
      text-transform: uppercase;
      color: var(--accent);
      margin-bottom: 8px;
    }}

    .hero h1 {{
      font-family: "Newsreader", Georgia, "Times New Roman", serif;
      font-size: clamp(2rem, 4.5vw, 3.2rem);
      font-weight: 500;
      line-height: 1.15;
      letter-spacing: -.01em;
      max-width: 900px;
    }}

    .hero__meta {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px 24px;
      margin-top: 18px;
      font-size: .88rem;
      color: var(--ink-dim);
    }}

    .hero__meta span {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}

    .hero__meta strong {{
      font-weight: 600;
      color: var(--ink);
    }}

    .hero__reason {{
      margin-top: 14px;
      max-width: 820px;
      font-size: .92rem;
      color: var(--ink-dim);
      line-height: 1.6;
      padding: 12px 16px;
      background: var(--surface-2);
      border-radius: var(--radius-sm);
      border-left: 3px solid var(--accent);
    }}

    .tidal {{
      padding: 28px 5vw 8px;
      border-bottom: 1px solid var(--border);
      background: var(--surface-1);
    }}

    .tidal__header {{
      max-width: 960px;
      margin-bottom: 18px;
    }}

    .tidal__header h2 {{
      font-family: "Newsreader", Georgia, serif;
      font-size: 1.45rem;
      font-weight: 550;
      margin-bottom: 4px;
    }}

    .tidal__header p,
    .tidal__warning {{
      color: var(--ink-dim);
      font-size: .86rem;
    }}

    .metrics {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      max-width: 1120px;
      margin-bottom: 16px;
    }}

    .metric {{
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: 12px 14px;
      background: var(--surface-0);
      min-width: 0;
    }}

    .metric__label {{
      display: block;
      color: var(--ink-dim);
      font-size: .72rem;
      font-weight: 700;
      text-transform: uppercase;
      margin-bottom: 3px;
    }}

    .metric strong {{
      display: block;
      font-size: 1.05rem;
      font-weight: 650;
      word-break: break-word;
    }}

    .metrics--card {{
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      margin-top: 14px;
      margin-bottom: 0;
      max-width: none;
    }}

    .metrics--card .metric {{
      padding: 9px 10px;
    }}

    .metrics--card .metric__label {{
      font-size: .62rem;
      line-height: 1.25;
    }}

    .metrics--card .metric strong {{
      font-size: .92rem;
    }}

    /* ── Grid ───────────────────────────────────────────── */
    .grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 24px;
      padding: 32px 5vw 56px;
    }}

    /* ── Card ───────────────────────────────────────────── */
    .card {{
      background: var(--surface-1);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      transition: box-shadow .25s ease, transform .25s ease;
      box-shadow: 0 1px 3px rgba(0,0,0,.04);
      cursor: pointer;
    }}

    .card:hover {{
      box-shadow: 0 12px 36px rgba(0,0,0,.10), 0 0 0 1px rgba(13,121,130,.08);
      transform: translateY(-2px);
    }}

    .card__media {{
      width: 100%;
      aspect-ratio: 16 / 9;
      overflow: hidden;
      background: #0e181a;
    }}

    .card__media img {{
      display: block;
      width: 100%;
      height: 100%;
      object-fit: cover;
    }}

    .card__body {{
      padding: 18px 20px 22px;
    }}

    .card__phase {{
      display: inline-block;
      font-size: .68rem;
      font-weight: 700;
      letter-spacing: .12em;
      text-transform: uppercase;
      color: var(--accent);
      margin-bottom: 4px;
    }}

    .card__body h2 {{
      font-family: "Newsreader", Georgia, serif;
      font-size: 1.25rem;
      font-weight: 550;
      letter-spacing: -.01em;
      margin-bottom: 6px;
    }}

    .card__body p {{
      font-size: .85rem;
      color: var(--ink-dim);
      line-height: 1.55;
    }}

    /* ── Footer ─────────────────────────────────────────── */
    .footer {{
      padding: 24px 5vw 40px;
      border-top: 1px solid var(--border);
      font-size: .78rem;
      color: var(--ink-faint);
      display: flex;
      flex-wrap: wrap;
      gap: 12px 32px;
      justify-content: space-between;
    }}

    .footer a {{
      color: var(--accent);
      text-decoration: none;
      font-weight: 500;
    }}

    .footer a:hover {{ text-decoration: underline; }}

    /* ── Lightbox ───────────────────────────────────────── */
    .lightbox {{
      position: fixed;
      inset: 0;
      z-index: 1000;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 40px;
      background: rgba(10, 18, 20, .92);
      backdrop-filter: blur(6px);
      -webkit-backdrop-filter: blur(6px);
      opacity: 0;
      visibility: hidden;
      transition: opacity .3s ease, visibility .3s ease;
    }}

    .lightbox.is-open {{
      opacity: 1;
      visibility: visible;
    }}

    .lightbox__panel {{
      position: relative;
      max-width: 92vw;
      max-height: 88vh;
      border-radius: var(--radius);
      overflow: hidden;
      background: #0e181a;
      box-shadow: 0 24px 80px rgba(0,0,0,.55);
      transform: scale(.92) translateY(12px);
      transition: transform .4s cubic-bezier(.22, 1, .36, 1);
    }}

    .lightbox.is-open .lightbox__panel {{
      transform: scale(1) translateY(0);
    }}

    .lightbox__panel img {{
      display: block;
      max-width: 100%;
      max-height: 80vh;
      width: auto;
      height: auto;
      object-fit: contain;
    }}

    .lightbox__caption {{
      padding: 14px 20px;
      background: rgba(0,0,0,.65);
      color: #eae8dd;
      font-size: .88rem;
      font-weight: 500;
      letter-spacing: .01em;
    }}

    .lightbox__close {{
      position: absolute;
      top: 12px;
      right: 16px;
      width: 36px;
      height: 36px;
      border: none;
      border-radius: 50%;
      background: rgba(0,0,0,.55);
      color: rgba(255,255,255,.85);
      font-size: 1.25rem;
      line-height: 36px;
      text-align: center;
      cursor: pointer;
      transition: background .2s ease, color .2s ease;
      z-index: 10;
    }}

    .lightbox__close:hover {{
      background: rgba(230,75,47,.85);
      color: #fff;
    }}

    /* ── Responsive ─────────────────────────────────────── */
    @media (max-width: 800px) {{
      .grid {{ grid-template-columns: 1fr; }}
      .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .hero {{ padding: 32px 5vw 24px; }}
      .hero h1 {{ font-size: 1.7rem; }}
      .lightbox {{ padding: 16px; }}
      .lightbox__panel {{ max-width: 98vw; }}
    }}

    @media (max-width: 520px) {{
      .metrics {{ grid-template-columns: 1fr; }}
      .metrics--card {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <header class="hero">
    <span class="hero__eyebrow">Sentinel‑2 Shoreline Extraction</span>
    <h1>Four‑phase pipeline demonstration</h1>
    <div class="hero__meta">
      <span><strong>Scene</strong> {html.escape(str(scene_id))}</span>
      <span><strong>Source</strong> {html.escape(str(source_label))}</span>
    </div>
    <div class="hero__reason">{html.escape(str(selection_reason))}</div>
  </header>

  {tidal_summary_html}

  <main class="grid">{''.join(cards)}</main>

  <div class="lightbox" id="lightbox" aria-hidden="true" role="dialog" aria-label="Image preview">
    <div class="lightbox__panel">
      <button class="lightbox__close" id="lightbox-close" aria-label="Close preview">&times;</button>
      <img id="lightbox-image" src="" alt="" />
      <div class="lightbox__caption" id="lightbox-caption"></div>
    </div>
  </div>

  <footer class="footer">
    <span>Sentinel-2 L2A &middot; AWEI_sh water score &middot; Shoreline postprocessing</span>
    <span>Generated by shoreline_extraction pipeline</span>
  </footer>

  <script>
    (function() {{
      var lightbox = document.getElementById('lightbox');
      var lightboxImage = document.getElementById('lightbox-image');
      var lightboxCaption = document.getElementById('lightbox-caption');
      var closeBtn = document.getElementById('lightbox-close');

      function openLightbox(imageSrc, title) {{
        lightboxImage.src = imageSrc;
        lightboxImage.alt = title;
        lightboxCaption.textContent = title;
        lightbox.classList.add('is-open');
        lightbox.setAttribute('aria-hidden', 'false');
        document.body.style.overflow = 'hidden';
      }}

      function closeLightbox() {{
        lightbox.classList.remove('is-open');
        lightbox.setAttribute('aria-hidden', 'true');
        document.body.style.overflow = '';
      }}

      document.querySelectorAll('.card[data-image]').forEach(function(card) {{
        card.addEventListener('click', function() {{
          openLightbox(card.dataset.image, card.dataset.title);
        }});
      }});

      closeBtn.addEventListener('click', function(e) {{
        e.stopPropagation();
        closeLightbox();
      }});

      lightbox.addEventListener('click', function(e) {{
        if (e.target === lightbox) {{
          closeLightbox();
        }}
      }});

      document.addEventListener('keydown', function(e) {{
        if (e.key === 'Escape' && lightbox.classList.contains('is-open')) {{
          closeLightbox();
        }}
      }});
    }})();
  </script>
</body>
</html>"""
    output_path.write_text(document, encoding="utf-8")
    return output_path
