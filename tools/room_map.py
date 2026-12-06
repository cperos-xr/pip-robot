#!/usr/bin/env python3
"""Room map from marker hunts: where the wall markers are, where the robot went, what the distance beam saw.

    python3 tools/room_map.py <files...> [--out map.png] [--json map.json] [--sim tools/sim/rooms/my_room.json]

<files>: marker runs (data/markers/*.json, robotd/markers.py) and drive recordings (data/drive_rec/*.json,
robotd/bump.py), from the robot. The two folders use the same file names: copy them into separate folders. Each
marker run is paired with the recordings that overlap it in time; several runs are combined into one map.

How: the robot spins in place to look around, so everything seen during one look-around is seen from one spot. That
links the markers seen there to each other. Between spots it drives straight; the wheel powers give a rough distance
(dead reckoning, trusted little). A least-squares fit places the spots and the markers so that every sighting,
every marker's facing direction and every drive between spots agree as well as they can (a robust loss, so a bad
sighting or a drive spent pushing against a wall does not bend the map). Each run keeps its own IMU heading (it
starts from zero when robotd starts) with a small drift allowed; runs are tied together by the markers they share.

With the spots placed, every distance beam reading marks the cell it hit as occupied and the cells it passed
through as free (an occupancy grid), so things seen from several places sharpen and stray readings fade.
--sim writes the grid as a room for the simulator (tools/sim/pipsim.py --room ...): occupied cells merged into boxes,
plus the markers.

The map is turned so the walls run along x and y (from the markers' facing directions).
Scale comes from the marker size and the camera's field of view (markers cfg: size_m, hfov_deg): if the map is too big
or too small, measure one robot-to-marker distance and correct hfov_deg. The first marker found sits at the origin.
"""
import argparse
import json
import math
import sys

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

CAM_X = 0.10       # camera ahead of the wheel axle (m) (guess)
TOF_X = 0.15       # distance sensor ahead of the wheel axle (m)
DEAD, V_REF, P_REF = 50, 0.39, 88   # wheel power -> speed (measured on the hard floor; see tools/sim/pipsim.py)
TOF_MAX = 2.0      # beam readings further than this are left out (the cone is wide out there)
CELL = 0.05        # occupancy grid cell (m)


def speed(p):
    a = np.abs(p)
    return np.where(a <= DEAD, 0.0, np.sign(p) * V_REF * (a - DEAD) / (P_REF - DEAD))


# ---------------------------------------------------------------------- loading
def load(paths):
    mks, recs = [], []
    for p in paths:
        d = json.load(open(p))
        if "sightings" in d:
            mks.append(d)
        elif "rows" in d:
            recs.append(d)
    if not mks:
        sys.exit("no marker file (data/markers/*.json) given")
    return sorted(mks, key=lambda m: m["t0"]), recs


def timeline(mk, recs):
    """Recorder rows inside one marker run as arrays: t (abs s), yaw (deg), left, right, tof (mm)."""
    t0 = mk["t0"]
    t1 = t0 + max((s["t"] for s in mk["sightings"]), default=0) + 5
    rows = []
    for r in recs:
        c = r["cols"]
        it, iy, il, ir, id_ = (c.index(k) for k in ("ms", "yaw_dd", "left", "right", "tof_mm"))
        for row in r["rows"]:
            t = r["t0"] + row[it] / 1000
            if t0 - 5 <= t <= t1:
                rows.append((t, row[iy] / 10, row[il], row[ir], row[id_]))
    if not rows:
        return None
    a = np.array(sorted(rows), dtype=float)
    tl = {"t": a[:, 0], "yaw": a[:, 1], "l": a[:, 2], "r": a[:, 3], "tof": a[:, 4]}
    # spots: rows not driving forward/back (still or spinning in place); drives dead-reckoned in the IMU frame
    fwd = (tl["l"] + tl["r"]) / 2
    turn = np.abs(tl["l"] - tl["r"]) / 2
    driving = (np.abs(fwd) > 20) & (np.abs(fwd) > turn)
    spot = np.full(len(fwd), -1)
    k, prev = -1, True
    for i, dr in enumerate(driving):
        if not dr:
            if prev:
                k += 1
            spot[i] = k
        prev = dr
    dt = np.diff(tl["t"], prepend=tl["t"][0]).clip(0, 0.1)
    v = speed(fwd) * driving
    h = np.radians(tl["yaw"])
    tl.update(spot=spot, dx=v * dt * np.cos(h), dy=v * dt * np.sin(h))
    return tl


# ---------------------------------------------------------------------- the fit
def build(runs, max_id):
    """runs: [(marker doc, timeline)] -> problem description (nodes, sightings, odometry links)."""
    S = []          # sightings: (node, marker id, d, bearing, normal, yaw)
    nodes = []      # (run, key) ; key = ("spot", k) or ("frame", t)
    node_t = []     # (start, end) abs time
    odo = []        # (a, b, dx, dy)
    for ri, (mk, tl) in enumerate(runs):
        first = len(nodes)
        found = set(i for i in mk.get("found", []) if i <= max_id)
        for s in mk["sightings"]:
            if s["id"] > max_id or (found and s["id"] not in found):
                continue
            t = mk["t0"] + s["t"]
            if tl is not None:
                i = min(int(np.searchsorted(tl["t"], t)), len(tl["t"]) - 1)
                sp = int(tl["spot"][i])
                key = ("spot", sp) if sp >= 0 else ("frame", round(t, 2))
            else:
                key = ("frame", round(t, 2))
            nk = (ri, key)
            if nk not in nodes:
                nodes.append(nk)
                if key[0] == "spot":
                    m = np.where(tl["spot"] == key[1])[0]
                    node_t.append((tl["t"][m[0]], tl["t"][m[-1]]))
                else:
                    node_t.append((t, t))
            S.append((nodes.index(nk), s["id"], s["d"], s["bearing"], s["normal"], s["yaw"]))
        if tl is not None:
            mine = sorted(range(first, len(nodes)), key=lambda j: node_t[j][0])
            for a, b in zip(mine, mine[1:]):
                m = (tl["t"] > node_t[a][1]) & (tl["t"] <= node_t[b][0])
                odo.append((a, b, float(tl["dx"][m].sum()), float(tl["dy"][m].sum())))
    return nodes, node_t, S, odo


def solve(runs, max_id=11):
    nodes, node_t, S, odo = build(runs, max_id)
    if not S:
        sys.exit("no marker sightings")
    ids = sorted({s[1] for s in S})
    mi = {m: k for k, m in enumerate(ids)}
    N, M = len(nodes), len(ids)
    sj = np.array([s[0] for s in S])
    sk = np.array([mi[s[1]] for s in S])
    sd = np.array([s[2] for s in S])
    sb = np.radians([s[3] for s in S])
    sn = np.radians([s[4] for s in S])
    sy = np.radians([s[5] for s in S])
    oa = np.array([o[0] for o in odo], dtype=int)
    ob = np.array([o[1] for o in odo], dtype=int)
    od = np.array([[o[2], o[3]] for o in odo]).reshape(-1, 2)
    run_of = np.array([n[0] for n in nodes])

    # initial guess, run by run: dead-reckoned spots, markers from their first sighting; later runs rotated and
    # shifted onto the markers already placed (2D Procrustes)
    pos, dh = np.zeros((N, 2)), np.zeros(N)
    mpos, mdir, have = np.zeros((M, 2)), np.zeros(M), np.zeros(M, bool)
    for ri in range(len(runs)):
        mine = np.where(run_of == ri)[0]
        for a, b, d in zip(oa, ob, od):
            if run_of[a] == ri:
                pos[b] = pos[a] + d
        est = {}
        for i in np.where(np.isin(sj, mine))[0]:
            k = sk[i]
            if k in est:
                continue
            j, h = sj[i], sy[i]
            c = pos[j] + CAM_X * np.array([math.cos(h), math.sin(h)])
            est[k] = (c + sd[i] * np.array([math.cos(h + sb[i]), math.sin(h + sb[i])]), h + sn[i])
        shared = [k for k in est if have[k]]
        if shared and ri > 0:
            A = np.array([est[k][0] for k in shared])
            B = np.array([mpos[k] for k in shared])
            if len(shared) >= 2:
                ac, bc = A.mean(0), B.mean(0)
                U, _, Vt = np.linalg.svd((A - ac).T @ (B - bc))
                R = (U @ Vt).T
                if np.linalg.det(R) < 0:
                    R = np.eye(2)
                rot = math.atan2(R[1, 0], R[0, 0])
            else:
                rot = math.atan2(math.sin(mdir[shared[0]] - est[shared[0]][1]), math.cos(mdir[shared[0]] - est[shared[0]][1]))
                R = np.array([[math.cos(rot), -math.sin(rot)], [math.sin(rot), math.cos(rot)]])
                ac, bc = A.mean(0), B.mean(0)
            off = bc - R @ ac
            pos[mine] = pos[mine] @ R.T + off
            dh[mine] = rot
            est = {k: (R @ p + off, f + rot) for k, (p, f) in est.items()}
        for k, (p, f) in est.items():
            if not have[k]:
                mpos[k], mdir[k], have[k] = p, f, True
    ref = sk[np.argmin([node_t[j][0] for j in sj])]
    shift = mpos[ref].copy()
    pos -= shift
    mpos -= shift
    x0 = np.concatenate([pos.ravel(), dh, mpos.ravel(), mdir])
    iP, iH, iQ, iF = 0, 2 * N, 3 * N, 3 * N + 2 * M
    first_node = [int(np.where(run_of == ri)[0][0]) for ri in range(len(runs)) if (run_of == ri).any()]

    def unpack(x):
        return x[:iH].reshape(N, 2), x[iH:iQ], x[iQ:iF].reshape(M, 2), x[iF:]

    sig_s = 0.04 + 0.06 * sd
    sig_o = 0.15 + 0.35 * np.hypot(od[:, 0], od[:, 1]) if len(odo) else np.zeros(0)

    def resid(x):
        p, h_, q, f = unpack(x)
        h = sy + h_[sj]
        c = p[sj] + CAM_X * np.stack([np.cos(h), np.sin(h)], 1)
        pred = c + sd[:, None] * np.stack([np.cos(h + sb), np.sin(h + sb)], 1)
        r1 = (pred - q[sk]) / sig_s[:, None]
        r2 = np.remainder(h + sn - f[sk] + np.pi, 2 * np.pi) - np.pi
        out = [r1.ravel(), r2 / math.radians(15)]
        if len(odo):
            out += [((p[ob] - p[oa] - od) / sig_o[:, None]).ravel(), (h_[ob] - h_[oa]) / math.radians(4)]
        out += [h_[first_node[:1]] / math.radians(1), q[ref] / 0.01]
        return np.concatenate(out)

    nS, nO = len(S), len(odo)
    J = lil_matrix((3 * nS + 3 * nO + 3, len(x0)), dtype=int)
    for i in range(nS):
        j, k = sj[i], sk[i]
        for rrow in (2 * i, 2 * i + 1, 2 * nS + i):
            J[rrow, [iP + 2 * j, iP + 2 * j + 1, iH + j, iQ + 2 * k, iQ + 2 * k + 1, iF + k]] = 1
    base = 3 * nS
    for i in range(nO):
        a, b = oa[i], ob[i]
        J[base + 2 * i, [iP + 2 * a, iP + 2 * b]] = 1
        J[base + 2 * i + 1, [iP + 2 * a + 1, iP + 2 * b + 1]] = 1
        J[base + 2 * nO + i, [iH + a, iH + b]] = 1
    g = base + 3 * nO
    J[g, iH + first_node[0]] = 1
    J[g + 1, iQ + 2 * ref] = 1
    J[g + 2, iQ + 2 * ref + 1] = 1

    fit = least_squares(resid, x0, jac_sparsity=J, loss="soft_l1", f_scale=2.0, x_scale="jac", max_nfev=200)
    p, h_, q, f = unpack(fit.x)
    r = resid(fit.x)
    per = {}
    rp = np.hypot(*((p[sj] + CAM_X * np.stack([np.cos(sy + h_[sj]), np.sin(sy + h_[sj])], 1)
                     + sd[:, None] * np.stack([np.cos(sy + h_[sj] + sb), np.sin(sy + h_[sj] + sb)], 1)) - q[sk]).T)
    for k in range(M):
        per[ids[k]] = float(np.median(rp[sk == k]))
    return {"ids": ids, "markers": q, "dirs": f, "nodes": nodes, "node_pos": p, "node_dh": h_,
            "cost": float(np.median(np.abs(r))), "n_sight": nS, "spread": per,
            "count": {m: int((sk == mi[m]).sum()) for m in ids}}


def square_up(res):
    """Turn the whole map so the walls run along x and y: walls meet at right angles, so the markers' facing
    directions cluster every 90 deg; their mean (mod 90) is how far the map is tilted."""
    f = res["dirs"]
    w = np.array([res["count"][m] for m in res["ids"]], dtype=float)
    tilt = math.atan2((w * np.sin(4 * f)).sum(), (w * np.cos(4 * f)).sum()) / 4
    c, s = math.cos(-tilt), math.sin(-tilt)
    R = np.array([[c, -s], [s, c]])
    res["markers"] = res["markers"] @ R.T
    res["node_pos"] = res["node_pos"] @ R.T
    res["dirs"] = f - tilt
    res["node_dh"] = res["node_dh"] - tilt
    res["tilt"] = math.degrees(tilt)
    return res


def track(res, runs):
    """Per run: robot position and heading correction for every recorder row (spots from the fit, drives
    dead-reckoned and stretched to land on the next placed spot)."""
    out = []
    for ri, (mk, tl) in enumerate(runs):
        if tl is None:
            continue
        n = len(tl["t"])
        placed = {key[1]: j for j, (r, key) in enumerate(res["nodes"]) if r == ri and key[0] == "spot"}
        xy, dh = np.full((n, 2), np.nan), np.full(n, np.nan)
        for i in range(n):
            j = placed.get(int(tl["spot"][i]))
            if j is not None:
                xy[i], dh[i] = res["node_pos"][j], res["node_dh"][j]
        known = np.where(~np.isnan(xy[:, 0]))[0]
        if not len(known):
            continue
        raw = np.cumsum(np.stack([tl["dx"], tl["dy"]], 1), 0)
        for a, b in zip(known, known[1:]):
            if b - a <= 1:
                continue
            seg = raw[a:b + 1] - raw[a]
            err = (xy[b] - xy[a]) - seg[-1]
            w = np.linspace(0, 1, b - a + 1)[:, None]
            xy[a:b + 1] = xy[a] + seg + w * err
            dh[a:b + 1] = np.linspace(dh[a], dh[b], b - a + 1)
        f, l = known[0], known[-1]
        xy[:f], dh[:f] = xy[f] + raw[:f] - raw[f], dh[f]
        xy[l:], dh[l:] = xy[l] + raw[l:] - raw[l], dh[l]
        h = np.radians(tl["yaw"]) + dh
        out.append({"xy": xy, "h": h, "tof": tl["tof"]})
    return out


# ---------------------------------------------------------------------- occupancy grid
def grid(tracks, markers):
    pts = [t["xy"] for t in tracks] + [markers]
    allp = np.concatenate(pts)
    lo = np.nanmin(allp, 0) - 2.2
    hi = np.nanmax(allp, 0) + 2.2
    W, H = (np.ceil((hi - lo) / CELL)).astype(int)
    L = np.zeros((W, H))
    hits = np.zeros((W, H))

    def cells(xy):
        c = np.floor((xy - lo) / CELL).astype(int)
        ok = (c[:, 0] >= 0) & (c[:, 0] < W) & (c[:, 1] >= 0) & (c[:, 1] < H)
        return c[ok]

    for t in tracks:
        ok = (t["tof"] > 0) & (t["tof"] < TOF_MAX * 1000) & ~np.isnan(t["xy"][:, 0])
        xy, h, rng = t["xy"][ok][::2], t["h"][ok][::2], TOF_X + t["tof"][ok][::2] / 1000
        u = np.stack([np.cos(h), np.sin(h)], 1)
        src = xy + TOF_X * u
        # free: along the beam up to one cell short of the hit
        steps = np.arange(0, TOF_MAX, CELL * 0.8)
        for s in steps:
            m = s < (rng - TOF_X - CELL * 1.5)
            if m.any():
                c = cells(src[m] + s * u[m])
                np.add.at(L, (c[:, 0], c[:, 1]), -0.25)
        c = cells(xy + rng[:, None] * u)
        np.add.at(L, (c[:, 0], c[:, 1]), 0.9)
        np.add.at(hits, (c[:, 0], c[:, 1]), 1)
        # where the robot drove is free (its own footprint, ~10 cm round the axle centre)
        for dx in np.arange(-0.1, 0.11, CELL):
            for dy in np.arange(-0.1, 0.11, CELL):
                c = cells(t["xy"][~np.isnan(t["xy"][:, 0])][::5] + (dx, dy))
                np.add.at(L, (c[:, 0], c[:, 1]), -1.0)
    L = L.clip(-4, 6)
    occ = (L > 1.0) & (hits >= 2)
    return {"lo": lo, "L": L, "occ": occ, "free": L < -0.5}


def boxes(occ):
    """Merge occupied cells into rectangles: runs along x, then stack equal runs along y."""
    W, H = occ.shape
    runs = {}
    for j in range(H):
        i = 0
        while i < W:
            if occ[i, j]:
                a = i
                while i < W and occ[i, j]:
                    i += 1
                runs.setdefault((a, i), []).append(j)
            else:
                i += 1
    out = []
    for (a, b), js in runs.items():
        start = prev = js[0]
        for j in js[1:] + [None]:
            if j is not None and j == prev + 1:
                prev = j
                continue
            out.append((a, start, b - a, prev - start + 1))
            if j is not None:
                start = prev = j
    return out


# ---------------------------------------------------------------------- outputs
def draw(res, tracks, g, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 9))
    lo, L = g["lo"], g["L"]
    img = np.full(L.shape, 0.5)
    img[g["free"]] = 1.0
    img[g["occ"]] = 0.0
    W, H = L.shape
    ax.imshow(img.T, origin="lower", cmap="gray", vmin=0, vmax=1, interpolation="nearest",
              extent=(lo[0], lo[0] + W * CELL, lo[1], lo[1] + H * CELL))
    for t in tracks:
        ax.plot(t["xy"][:, 0], t["xy"][:, 1], "-", c="#3a7bd5", lw=0.7, alpha=0.6)
    sp = np.array([res["node_pos"][j] for j, (_, k) in enumerate(res["nodes"]) if k[0] == "spot"])
    if len(sp):
        ax.scatter(sp[:, 0], sp[:, 1], s=14, c="#3a7bd5", zorder=3)
    for k, m in enumerate(res["ids"]):
        x, y = res["markers"][k]
        f = res["dirs"][k]
        ax.plot([x - 0.2 * math.sin(f), x + 0.2 * math.sin(f)], [y + 0.2 * math.cos(f), y - 0.2 * math.cos(f)],
                c="#c0392b", lw=4, solid_capstyle="butt", zorder=4)
        ax.annotate("", (x + 0.25 * math.cos(f), y + 0.25 * math.sin(f)), (x, y),
                    arrowprops=dict(arrowstyle="->", color="#c0392b"), zorder=4)
        ax.text(x + 0.4 * math.cos(f), y + 0.4 * math.sin(f), f"#{m}", color="#c0392b", fontsize=12,
                ha="center", va="center", weight="bold", zorder=5)
    occ_xy = np.argwhere(g["occ"]) * CELL + lo
    allp = np.concatenate([res["markers"], sp if len(sp) else res["markers"], occ_xy if len(occ_xy) else res["markers"]])
    a, b = allp.min(0) - 0.4, allp.max(0) + 0.4
    ax.set_xlim(a[0], b[0])
    ax.set_ylim(a[1], b[1])
    ax.set_aspect("equal")
    ax.grid(alpha=0.25)
    ax.set_xlabel("m")
    ax.set_ylabel("m")
    ax.set_title(f"Room map: {len(res['ids'])} markers, {len(sp)} look-around spots "
                 f"(black = something there, white = driven/seen through, grey = unknown)", fontsize=9)
    fig.savefig(out, dpi=110, bbox_inches="tight")


def sim_room(res, g, tracks, path, name):
    """Boxes for the simulator: what the beam hit (gaps of one cell closed, so the simulated robot cannot slip
    through a speckled wall) and, as "unknown", the edge of everything never seen (the simulated room ends where the
    real robot's knowledge ends). Cells far inside either are left out: nothing can reach them."""
    from scipy.ndimage import binary_closing, binary_dilation
    lo = g["lo"]
    near_free = binary_dilation(g["free"], iterations=3)
    sure_free = g["L"] < -1.5                             # driven over / looked through many times: never filled
    seen = (binary_closing(g["occ"], structure=np.ones((3, 3))) & ~sure_free) | g["occ"]
    seen &= near_free
    unknown = ~g["free"] & ~seen & near_free
    sp = np.array([res["node_pos"][j] for j, (_, k) in enumerate(res["nodes"]) if k[0] == "spot"])
    pts = np.concatenate([np.argwhere(seen | (unknown & binary_dilation(g["free"], iterations=1))) * CELL + lo,
                          res["markers"], sp])
    a = pts.min(0) - 0.15
    b = pts.max(0) + 0.15
    obs = []
    for kind, m in (("seen", seen), ("unknown", unknown)):
        for (i, j, w, h) in boxes(m):
            x, y = lo[0] + i * CELL - a[0], lo[1] + j * CELL - a[1]
            obs.append({"name": kind, "rect": [round(x, 3), round(y, 3), round(w * CELL, 3), round(h * CELL, 3)],
                        "z": [0, 0.5], "kind": kind})
    from scipy.ndimage import distance_transform_edt     # start: the free cell furthest from anything
    room_free = g["free"] & ~seen & ~unknown
    clear = distance_transform_edt(~(seen | unknown)) * room_free
    ci, cj = np.unravel_index(int(np.argmax(clear)), clear.shape)
    sx, sy = lo[0] + (ci + 0.5) * CELL - a[0], lo[1] + (cj + 0.5) * CELL - a[1]
    doc = {"name": name, "note": "made by tools/room_map.py from marker hunts: 'seen' boxes = cells the distance beam hit "
                                 "from several places (heights unknown: 0-50 cm); 'unknown' = the edge of what the robot "
                                 "has not seen yet; markers = the printed wall markers",
           "size": [round(float(b[0] - a[0]), 2), round(float(b[1] - a[1]), 2)],
           "start": [round(float(sx), 2), round(float(sy), 2), 0],
           "obstacles": obs,
           "markers": [{"id": m, "x": round(float(res["markers"][k][0] - a[0]), 3),
                        "y": round(float(res["markers"][k][1] - a[1]), 3),
                        "facing": round(math.degrees(float(res["dirs"][k])) % 360, 1)} for k, m in enumerate(res["ids"])]}
    json.dump(doc, open(path, "w"), indent=1)
    return doc


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", default="room_map.png")
    ap.add_argument("--json")
    ap.add_argument("--sim", help="write a simulator room here")
    ap.add_argument("--max-id", type=int, default=11)
    a = ap.parse_args()
    mks, recs = load(a.files)
    runs = [(mk, timeline(mk, recs)) for mk in mks]
    res = square_up(solve(runs, a.max_id))
    tracks = track(res, runs)
    g = grid(tracks, res["markers"])
    draw(res, tracks, g, a.out)
    nsp = sum(k[0] == "spot" for _, k in res["nodes"])
    print(f"{len(runs)} run(s), {len(res['ids'])} markers, {nsp} look-around spots, {res['n_sight']} sightings, "
          f"fit error {res['cost']:.2f}, {int(g['occ'].sum())} occupied cells, turned {-res['tilt']:+.0f} deg to square the walls")
    for k, m in enumerate(res["ids"]):
        x, y = res["markers"][k]
        print(f"  #{m:<3} at ({x:+.2f}, {y:+.2f}) m, facing {math.degrees(res['dirs'][k]) % 360:5.0f} deg, "
              f"seen {res['count'][m]}x, sightings disagree by {res['spread'][m] * 100:.0f} cm (median)")
    if a.json:
        json.dump({"markers": {str(m): {"x": round(float(res["markers"][k][0]), 3), "y": round(float(res["markers"][k][1]), 3),
                                        "facing_deg": round(math.degrees(res["dirs"][k]) % 360, 1)}
                               for k, m in enumerate(res["ids"])}}, open(a.json, "w"))
    if a.sim:
        doc = sim_room(res, g, tracks, a.sim, "room from marker hunts")
        print(f"sim room: {a.sim} ({doc['size'][0]} x {doc['size'][1]} m, {len(doc['obstacles'])} boxes)")
    print(f"map: {a.out}")


if __name__ == "__main__":
    main()
