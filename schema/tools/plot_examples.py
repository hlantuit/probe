"""Presentation proof: draw the three plot types the portal needs straight from the PSDB views.

  depth profile   (axis = depth below surface)      -> BK-8 core
  transect        (axis = distance along transect)  -> MKh-3 upper horizontal transect
  exposure face   (axis = elevation a.s.l.)          -> Duvanny Yar 1999 wedge

Run: .venv/Scripts/python tools/plot_examples.py out/psdb_examples.gpkg out/figures
The axis comes from the data (v_plot_points.plot_axis), not from the script.
"""
import sqlite3
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

S1, S2, S3 = "#2a78d6", "#eb6834", "#1baf7a"           # categorical slots 1-3 (dataviz reference palette)
INK, INK2, GRID, SURF = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
plt.rcParams.update({"figure.facecolor": SURF, "axes.facecolor": SURF, "axes.edgecolor": INK2,
                     "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2, "font.size": 9,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False,
                     "axes.spines.right": False, "legend.frameon": False})


def q(con, sql, *a):
    return con.execute(sql, a).fetchall()


def broken(pts, gap):
    """(position, value) pairs -> x, y lists with a break wherever positions jump by more than `gap`
    (a line must not imply data across an unsampled stretch, e.g. the ice wedge)."""
    xs, ys, last = [], [], None
    for pos, val in pts:
        if last is not None and pos - last > gap:
            xs.append(float("nan"))
            ys.append(float("nan"))
        xs.append(val)
        ys.append(pos)
        last = pos
    return xs, ys


def bk8(con, out):
    iso = q(con, """SELECT p.plot_position, p.value_norm FROM v_plot_points p JOIN sample s ON s.sample_id=p.subject_id
                    WHERE p.sf_label='BK-8' AND p.variable_code='d18O_water' AND s.material_type_code IN ('pore_water','meltwater')
                    ORDER BY p.plot_position""")
    toc_awi = q(con, """SELECT p.plot_position, p.value_norm FROM v_plot_points p JOIN measurement m
                        ON m.sample_id=p.subject_id AND m.variable_code=p.variable_code AND m.value_norm=p.value_norm
                        WHERE p.sf_label='BK-8' AND p.variable_code='toc_mass_fraction' AND m.lab_org_id IS NULL
                        ORDER BY p.plot_position""")
    toc_gfz = q(con, """SELECT p.plot_position, p.value_norm FROM v_plot_points p JOIN alternate_identifier a
                        ON a.entity_id=p.subject_id AND a.scheme='gfz_number'
                        WHERE p.variable_code='toc_mass_fraction' ORDER BY p.plot_position""")
    units = q(con, """SELECT i.label_as_given, v.depth_top_m, v.depth_bottom_m, i.ice_form_code FROM interval i
                      JOIN v_interval_position v ON v.interval_id=i.interval_id
                      WHERE i.sf_id='sf:bk8' AND i.interval_kind='cryostratigraphic_unit'""")
    fig, (a1, a2) = plt.subplots(1, 2, sharey=True, figsize=(7.2, 6.4), dpi=150)
    for ax in (a1, a2):
        for lab, t, b, ice in units:
            if ice:
                ax.axhspan(t, b, color="#dfe9f7", lw=0, zorder=0)
            ax.axhline(t, color=GRID, lw=0.8, zorder=1)
    a1.plot(*broken(iso, 1.0), color=S1, lw=1.5, marker="o", ms=4, label="pore water")
    a1.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(5))
    a1.set_xlabel("δ18O of pore water / wedge-ice meltwater (‰ VSMOW)")
    a1.set_ylabel("depth below surface (m)")
    a1.set_title("BK-8: water δ18O (PANGAEA.847262)", loc="left", color=INK, fontsize=9)
    a2.plot(*broken(toc_awi, 1.0), color=S1, lw=1.5, marker="o", ms=4,
            label="TOC, segment midpoints (847262)")
    a2.plot([v for _, v in toc_gfz], [d for d, _ in toc_gfz], color=S2, lw=0, marker="D", ms=4.5,
            label="TOC, GFZ subsample depths (867979)")
    a2.set_xlabel("TOC (wt %)")
    a2.set_title("TOC from two datasets on one core", loc="left", color=INK, fontsize=9)
    a2.legend(loc="lower right", fontsize=8)
    a1.text(a1.get_xlim()[0], 5.9, "  unit 4: ice wedge\n  (shaded)", color=INK2, fontsize=8, va="center")
    a1.invert_yaxis()
    fig.text(0.01, 0.005, "GFZ depths lie 0.05-0.28 m above the segment where 847262 prints the same values "
             "(kept as a recorded conflict, not resolved).", color=INK2, fontsize=7)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    p = out / "bk8_depth_profile.png"
    fig.savefig(p)
    plt.close(fig)
    return p, len(iso), len(toc_awi), len(toc_gfz)


def transect(con, out):
    pts = q(con, """SELECT plot_axis, plot_position, variable_code, value_norm FROM v_plot_points
                    WHERE sf_label='MKh-3 upper horizontal transect' ORDER BY plot_position""")
    axis = {a for a, *_ in pts}
    iso = [(x, v) for _, x, var, v in pts if var == "d18O_water"]
    ec = [(x, v) for _, x, var, v in pts if var == "ec_water"]
    fig, (a1, a2) = plt.subplots(2, 1, sharex=True, figsize=(7.2, 5.0), dpi=150)
    a1.plot(*zip(*iso), color=S1, lw=1.5, marker="o", ms=4)
    a1.set_ylabel("δ18O (‰ VSMOW)")
    a1.set_title("MKh-3 upper horizontal transect, 11.1 m a.s.l. (n=48, PANGAEA.904088)", loc="left", fontsize=9, color=INK)
    a2.plot(*zip(*ec), color=S3, lw=1.5, marker="s", ms=4)
    a2.set_ylabel("EC (µS/cm)")
    a2.set_title("same samples, EC from a second dataset (n=35, PANGAEA.615810)", loc="left", fontsize=9, color=INK)
    a2.set_xlabel("distance along transect (m) - INFERRED: (sample no. − 6) × 0.1 m")
    fig.tight_layout()
    p = out / "mkh3_transect.png"
    fig.savefig(p)
    plt.close(fig)
    return p, axis, len(iso), len(ec)


def face(con, out):
    pts = q(con, """SELECT p.plot_axis, sp.elevation_m_asl, sp.depth_m, p.value_norm FROM v_plot_points p
                    JOIN v_sample_position sp ON sp.sample_id=p.subject_id
                    WHERE p.sf_label='377-YuV' AND p.variable_code='d18O_water' ORDER BY sp.elevation_m_asl""")
    fig, ax = plt.subplots(figsize=(4.2, 5.0), dpi=150)
    ax.plot([v for *_, v in pts], [e for _, e, _, _ in pts], color=S1, lw=1.5, marker="o", ms=4)
    ax.set_ylabel("elevation (m a.s.l.); depth = 55 m − elevation")
    ax.set_xlabel("δ18O (‰ VSMOW)")
    ax.set_title("Duvanny Yar 1999, wedge 377 (PANGAEA.919554)", loc="left", fontsize=9, color=INK)
    fig.tight_layout()
    p = out / "duvanny_yar_face.png"
    fig.savefig(p)
    plt.close(fig)
    return p, {a for a, *_ in pts}, len(pts)


if __name__ == "__main__":
    db, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    print(bk8(con, out))
    print(transect(con, out))
    print(face(con, out))
