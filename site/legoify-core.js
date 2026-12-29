// LEGO-ify a part: the geometry behind legoify-part.html. No DOM here, so it also runs (and is tested) in Node.
// Units are millimetres. A "mesh" is { verts: Float64Array xyz..., tris: Uint32Array abc... } with outward winding.
// The CSG is manifold-3d (passed in as M, the initialised module), so every result is a closed, printable solid.

export const PITCH = 8;                       // LEGO grid, centre to centre
export const BIG = 1000;                      // "far": the length of cuts that must go all the way

// Screw presets for false bolts: clearance hole for the shank, clearance for the head (a little over ISO sizes).
export const BOLTS = {
  M2:   { shank: 2.4, head: 4.4 },
  'M2.5': { shank: 2.9, head: 5.4 },
  M3:   { shank: 3.4, head: 6.4 },
  M4:   { shank: 4.5, head: 8.4 },
};

// ---------- mesh prep ----------
// Triangle soup (as STL gives it) -> shared vertices. Exact float matches first; manifold's merge() closes the rest.
export function weld(pos) {
  const map = new Map(), verts = [], tris = new Uint32Array(pos.length / 3);
  for (let i = 0; i < pos.length; i += 3) {
    const k = pos[i] + ',' + pos[i + 1] + ',' + pos[i + 2];
    let id = map.get(k);
    if (id === undefined) { id = verts.length / 3; map.set(k, id); verts.push(pos[i], pos[i + 1], pos[i + 2]); }
    tris[i / 3] = id;
  }
  // drop degenerate triangles (two corners welded together)
  const keep = [];
  for (let t = 0; t < tris.length; t += 3) {
    const a = tris[t], b = tris[t + 1], c = tris[t + 2];
    if (a !== b && b !== c && a !== c) keep.push(a, b, c);
  }
  return { verts: Float64Array.from(verts), tris: Uint32Array.from(keep) };
}

export function toManifold(M, mesh) {
  const m = new M.Mesh({ numProp: 3, vertProperties: Float32Array.from(mesh.verts), triVerts: Uint32Array.from(mesh.tris) });
  m.merge();
  let man;
  try { man = new M.Manifold(m); }
  catch (e) { throw new Error('This model is not a closed solid (it has holes in its surface or loose triangles). Repair it first, for example with your slicer\'s "fix model" or Windows 3D Builder, and load it again.'); }
  if (man.status && man.status() !== 'NoError') throw new Error('The model could not be read as a solid (' + man.status() + '). Repair it and load it again.');
  return man;
}

export function fromManifold(man) {
  const g = man.getMesh(), np = g.numProp, vp = g.vertProperties, n = vp.length / np;
  const verts = new Float64Array(n * 3);
  for (let i = 0; i < n; i++) { verts[3 * i] = vp[np * i]; verts[3 * i + 1] = vp[np * i + 1]; verts[3 * i + 2] = vp[np * i + 2]; }
  return { verts, tris: Uint32Array.from(g.triVerts) };
}

// ---------- vectors ----------
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = a => Math.hypot(a[0], a[1], a[2]);
const norm = a => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const V = (mesh, i) => [mesh.verts[3 * i], mesh.verts[3 * i + 1], mesh.verts[3 * i + 2]];

function triNormal(mesh, t, unit = true) {   // unit normal, or area-weighted (length = 2 x area)
  const a = V(mesh, mesh.tris[3 * t]), b = V(mesh, mesh.tris[3 * t + 1]), c = V(mesh, mesh.tris[3 * t + 2]);
  const n = cross(sub(b, a), sub(c, a));
  return unit ? norm(n) : n;
}

// Directed edge a->b -> triangle that owns it. Keys fit in a double for any mesh under ~90M vertices.
export function edgeMap(mesh) {
  const nv = mesh.verts.length / 3, E = new Map(), T = mesh.tris;
  for (let t = 0; t < T.length / 3; t++)
    for (let k = 0; k < 3; k++) E.set(T[3 * t + k] * nv + T[3 * t + (k + 1) % 3], t);
  return E;
}

// ---------- pick a flat face ----------
// Grow from the clicked triangle over neighbours that face the same way (within angTol degrees of the CLICKED
// triangle, so it cannot creep round a curve) and lie on its plane (within distTol mm).
export function pickRegion(mesh, E, seed, angTol = 1.5, distTol = 0.05) {
  const nv = mesh.verts.length / 3, T = mesh.tris, n0 = triNormal(mesh, seed), p0 = V(mesh, T[3 * seed]);
  const d0 = dot(n0, p0), cosTol = Math.cos(angTol * Math.PI / 180);
  const inR = new Uint8Array(T.length / 3), region = [seed], stack = [seed];
  inR[seed] = 1;
  const ok = t => {
    if (dot(triNormal(mesh, t), n0) < cosTol) return false;
    for (let k = 0; k < 3; k++) if (Math.abs(dot(n0, V(mesh, T[3 * t + k])) - d0) > distTol) return false;
    return true;
  };
  while (stack.length) {
    const t = stack.pop();
    for (let k = 0; k < 3; k++) {
      const a = T[3 * t + k], b = T[3 * t + (k + 1) % 3], o = E.get(b * nv + a);
      if (o === undefined || inR[o]) continue;
      if (ok(o)) { inR[o] = 1; region.push(o); stack.push(o); }
    }
  }
  return { region, inR };
}

// Boundary loops of a region, as vertex indices in the region's winding (outer loop CCW seen from the normal).
export function regionLoops(mesh, E, region, inR) {
  const nv = mesh.verts.length / 3, T = mesh.tris, next = new Map();   // a -> [b...] boundary edges
  for (const t of region)
    for (let k = 0; k < 3; k++) {
      const a = T[3 * t + k], b = T[3 * t + (k + 1) % 3], o = E.get(b * nv + a);
      if (o === undefined || !inR[o]) { if (!next.has(a)) next.set(a, []); next.get(a).push(b); }
    }
  const loops = [];
  for (const start of [...next.keys()]) {
    while (next.has(start) && next.get(start).length) {
      const loop = [start];
      let cur = next.get(start).pop(), guard = 0;
      while (cur !== start && guard++ < 1e7) {
        loop.push(cur);
        const outs = next.get(cur);
        if (!outs || !outs.length) break;               // open chain: bad mesh, give up on this loop
        cur = outs.pop();
      }
      for (const [k, v] of next) if (!v.length) next.delete(k);
      if (cur === start && loop.length >= 3) loops.push(loop);
    }
  }
  return loops;
}

// ---------- 2D helpers ----------
export function area2(P) { let s = 0; for (let i = 0, j = P.length - 1; i < P.length; j = i++) s += (P[j][0] * P[i][1] - P[i][0] * P[j][1]); return s / 2; }
function hull(P) {
  const p = P.map(q => [q[0], q[1]]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cr = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], up = [];
  for (const q of p) { while (lo.length >= 2 && cr(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
  for (let i = p.length - 1; i >= 0; i--) { const q = p[i]; while (up.length >= 2 && cr(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}
// Angle (radians) of the smallest rectangle around the points; ties go to the angle nearest the x axis.
function minRectAngle(P) {
  const H = hull(P);
  let best = { area: Infinity, ang: 0 };
  for (let i = 0; i < H.length; i++) {
    const a = H[i], b = H[(i + 1) % H.length];
    let ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
    ang = ((ang % (Math.PI / 2)) + Math.PI / 2) % (Math.PI / 2);   // a rectangle repeats every 90 degrees
    const c = Math.cos(ang), s = Math.sin(ang);
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const q of H) { const x = q[0] * c + q[1] * s, y = -q[0] * s + q[1] * c; x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    const ar = (x1 - x0) * (y1 - y0), angN = Math.min(ang, Math.PI / 2 - ang);
    if (ar < best.area * (1 - 1e-6) || (ar < best.area * (1 + 1e-6) && angN < Math.min(best.ang, Math.PI / 2 - best.ang))) best = { area: ar, ang };
  }
  return best.ang;
}
export function pointInPolys(x, y, polys) {      // even-odd over every contour
  let inside = false;
  for (const P of polys)
    for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
      const xi = P[i][0], yi = P[i][1], xj = P[j][0], yj = P[j][1];
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
    }
  return inside;
}

// ---------- the face, in its own frame ----------
// Frame: origin at the corner of the smallest rectangle around the face, X along its width, Y along its length,
// Z out of the part. rot90 turns the frame a quarter turn (swaps which edge is "width").
export function analyseFace(mesh, E, seed, opts = {}) {
  const { region, inR } = pickRegion(mesh, E, seed, opts.angTol ?? 1.5, opts.distTol ?? 0.05);
  let nA = [0, 0, 0], area = 0;
  for (const t of region) { const w = triNormal(mesh, t, false); nA = [nA[0] + w[0], nA[1] + w[1], nA[2] + w[2]]; area += len(w) / 2; }
  const n = norm(nA);
  const loopsIdx = regionLoops(mesh, E, region, inR);
  if (!loopsIdx.length) throw new Error('Could not trace the edge of that face. Try another face, or repair the model.');
  let d = 0, cnt = 0;
  for (const t of region) for (let k = 0; k < 3; k++) { d += dot(n, V(mesh, mesh.tris[3 * t + k])); cnt++; }
  d /= cnt;
  // any in-plane basis
  const ref = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  const e1 = norm(cross(ref, n)), e2 = cross(n, e1);
  const proj = i => { const p = V(mesh, i); return [dot(p, e1), dot(p, e2)]; };
  const loops2 = loopsIdx.map(L => L.map(proj));
  // the outer loop is the one with the biggest positive area
  let outer = 0;
  loops2.forEach((L, i) => { if (area2(L) > area2(loops2[outer])) outer = i; });
  let ang = minRectAngle(loops2[outer]);
  {                                                    // width = the longer side, unless turned
    const c0 = Math.cos(ang), s0 = Math.sin(ang);
    let a0 = Infinity, a1 = -Infinity, b0 = Infinity, b1 = -Infinity;
    for (const q of loops2[outer]) { const x = q[0] * c0 + q[1] * s0, y = -q[0] * s0 + q[1] * c0; a0 = Math.min(a0, x); a1 = Math.max(a1, x); b0 = Math.min(b0, y); b1 = Math.max(b1, y); }
    if (a1 - a0 < b1 - b0 - 1e-6) ang += Math.PI / 2;
  }
  if (opts.rot90) ang += Math.PI / 2;
  const c = Math.cos(ang), s = Math.sin(ang);
  const rot = q => [q[0] * c + q[1] * s, -q[0] * s + q[1] * c];
  const R = loops2.map(L => L.map(rot));
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const q of R[outer]) { x0 = Math.min(x0, q[0]); x1 = Math.max(x1, q[0]); y0 = Math.min(y0, q[1]); y1 = Math.max(y1, q[1]); }
  const loops = R.map(L => L.map(q => [q[0] - x0, q[1] - y0]));
  const u = [e1[0] * c + e2[0] * s, e1[1] * c + e2[1] * s, e1[2] * c + e2[2] * s];
  const v = cross(n, u);
  const o = [n[0] * d + u[0] * x0 + v[0] * y0, n[1] * d + u[1] * x0 + v[1] * y0, n[2] * d + u[2] * x0 + v[2] * y0];
  // classify inner loops: does the surface across the edge go down into the part (a hole) or up (a boss, a stud)?
  const nv = mesh.verts.length / 3, kinds = loopsIdx.map((L, i) => {
    if (i === outer) return 'outer';
    let up = 0, down = 0;
    for (let k = 0; k < L.length; k++) {
      const a = L[k], b = L[(k + 1) % L.length], t = E.get(b * nv + a);
      if (t === undefined) continue;
      for (let j = 0; j < 3; j++) {
        const h = dot(n, V(mesh, mesh.tris[3 * t + j])) - d;
        if (h > 1e-3) up++; else if (h < -1e-3) down++;
      }
    }
    return up > down ? 'boss' : 'hole';
  });
  // make every loop CCW for manifold's CrossSection (fill rule Positive)
  const ccw = loops.map(L => (area2(L) < 0 ? L.slice().reverse() : L));
  return {
    region, n, u, v, o, d, area, width: x1 - x0, length: y1 - y0,
    loops: ccw, kinds, outer,
    holes: ccw.filter((_, i) => kinds[i] === 'hole'),
    bosses: ccw.filter((_, i) => kinds[i] === 'boss'),
  };
}

// Column-major 4x4 that takes face-frame coordinates to model coordinates.
export function frameMatrix(f) {
  const { u, v, n, o } = f;
  return [u[0], u[1], u[2], 0, v[0], v[1], v[2], 0, n[0], n[1], n[2], 0, o[0], o[1], o[2], 1];
}

// ---------- the plate ----------
// Plate size and where it sits on the face (face-frame mm). Corner 0..3 = which corner of the face's rectangle the
// plate's matching corner sits in: 0 bottom-left, 1 bottom-right, 2 top-right, 3 top-left (seen from outside).
export function plateLayout(face, o) {
  const gap = o.gap ?? 0.1;
  let pw, pl, nx, ny, fx, fy;
  if (o.sizeBy === 'mm') {
    pw = o.w; pl = o.l;
    nx = Math.max(1, Math.floor((pw + 2 * gap) / PITCH + 1e-6)); ny = Math.max(1, Math.floor((pl + 2 * gap) / PITCH + 1e-6));
    fx = (pw - (nx - 1) * PITCH) / 2; fy = (pl - (ny - 1) * PITCH) / 2;
  } else {
    nx = o.nx; ny = o.ny; pw = nx * PITCH - 2 * gap; pl = ny * PITCH - 2 * gap; fx = fy = PITCH / 2 - gap;
  }
  const c = o.corner ?? 0;
  const x0 = (c === 1 || c === 2 ? face.width - pw : 0) + (o.offX || 0);
  const y0 = (c === 2 || c === 3 ? face.length - pl : 0) + (o.offY || 0);
  return { pw, pl, nx, ny, fx, fy, x0, y0 };
}

// The biggest LEGO size that fits inside the face's rectangle.
export function fitStuds(face, gap = 0.1) {
  return { nx: Math.max(1, Math.floor((face.width + 2 * gap) / PITCH + 1e-6)), ny: Math.max(1, Math.floor((face.length + 2 * gap) / PITCH + 1e-6)) };
}

function cs(M, polys) { return new M.CrossSection(polys, 'Positive'); }
function circle2(M, x, y, r) { return M.CrossSection.circle(r, 48).translate([x, y]); }

// Build everything. Returns { result, plate, drilled, layout, studs, skipped, notes } (result, plate and drilled are
// Manifolds in model coordinates; the caller deletes them). plate = the added plate (studs only); drilled = the
// material the grid holes took out (holes only). Options:
//   kind 'stud' | 'hole' | 'none'     what goes on the face (none = only flatten / cut). Holes are drilled into the
//                                     part itself: no plate, no added thickness, the outline stays as it is
//   holeDepth                         how deep the grid holes go from the face; 0 = all the way through
//   placement 'top' | 'flush'         plate on top of the face, or sunk into the part so the face keeps its height
//   flatten                           remove whatever sticks up from the face inside its outline (old studs)
//   clip                              trim the plate to the face's outline
//   autoHoles, clearance              cut the part's holes through the plate, this much bigger all round (grid holes:
//                                     leave out the ones that would touch the part's own holes)
//   thick, studD, studH, holeD        plate thickness, stud diameter and height, grid hole diameter
//   bolts [{x, y, size, seat, intoPart}]  false bolts: x,y in the face frame; head clearance from `seat` mm below the
//                                     plate top up to "far"; shank clearance down through the plate (and the part).
//                                     With grid holes there is no plate: `seat` counts from the face, the shank goes through
export function legoify(M, part, face, o) {
  const notes = [], L = plateLayout(face, o), T = o.thick ?? 3.2, mat = frameMatrix(face);
  const z0 = o.placement === 'flush' ? -T : 0, zTop = z0 + T;       // the stud plate's bottom and top
  const trash = [];
  const keep = x => (trash.push(x), x);
  const outer = keep(cs(M, [face.loops[face.outer]]));
  let work = part;
  // 1. take away what sticks up from the face, inside its outline (old studs)
  if (o.flatten) {
    const prism = keep(keep(outer.offset(0.01, 'Miter', 2)).extrude(BIG));
    work = keep(work.subtract(keep(prism.transform(mat))));
  }
  // the plate's footprint: a rectangle, maybe clipped to the face
  let foot = keep(M.CrossSection.square([L.pw, L.pl]).translate([L.x0, L.y0]));
  if (o.clip) foot = keep(foot.intersect(outer));
  // sunk flush: a plate's thickness comes out of the part under the footprint only
  if (o.placement === 'flush' && o.kind === 'stud' && !foot.isEmpty()) {
    const pocket = keep(keep(foot.extrude(BIG)).translate([0, 0, -T]));
    work = keep(work.subtract(keep(pocket.transform(mat))));
  }
  if (o.kind === 'none') {
    const result = work === part ? part.translate([0, 0, 0]) : work.translate([0, 0, 0]);
    trash.forEach(x => { if (x !== part) try { x.delete(); } catch (e) {} });
    return { result, plate: null, drilled: null, layout: L, studs: 0, skipped: 0, notes };
  }
  if (o.kind === 'hole') return drillGrid(M, part, work, face, o, L, mat, outer, keep, trash, notes);
  // 2. the plate's outline: the footprint minus the part's holes and the bolt heads
  let region = foot;
  const cuts = [];
  if (o.autoHoles && face.holes.length) {
    const cl = o.clearance ?? 0.2;
    for (const h of face.holes) cuts.push(keep(keep(cs(M, [h])).offset(cl, 'Round', 2, 48)));
  }
  const bolts = (o.bolts || []).map(b => ({ ...BOLTS[b.size] || BOLTS.M3, ...b }));
  for (const b of bolts) if ((b.seat ?? T) >= T - 1e-6) cuts.push(keep(circle2(M, b.x, b.y, b.head / 2)));
  if (cuts.length) region = keep(region.subtract(keep(M.CrossSection.union(cuts))));
  if (region.isEmpty() || region.area() < 1) throw new Error('The plate is all cut away: it does not cover the face. Check its size, corner and offsets.');
  let plate = keep(region.extrude(T).translate([0, 0, z0]));
  // bolts seated part-way down the plate: a head pocket from the seat up, a shank hole down through
  for (const b of bolts) {
    const seat = b.seat ?? T;
    const parts = [];
    if (seat < T - 1e-6) parts.push(keep(M.Manifold.cylinder(BIG, b.head / 2, b.head / 2, 48).translate([b.x, b.y, zTop - seat])));
    parts.push(keep(M.Manifold.cylinder(BIG, b.shank / 2, b.shank / 2, 32).translate([b.x, b.y, (b.intoPart ? -BIG / 2 : z0 - 0.01)])));
    plate = keep(plate.subtract(keep(M.Manifold.union(parts))));
  }
  // 3. studs wherever a whole one fits on what is left of the plate
  const r = (o.studD ?? 5.1) / 2, { fits, skipped } = gridFits(L, region.toPolygons(), r, 0.3, bolts);
  if (fits.length) {
    const H = o.studH ?? 1.8;
    const studs = fits.map(([x, y]) => keep(M.Manifold.cylinder(H + 0.01, r, r, 48).translate([x, y, zTop - 0.01])));
    plate = keep(M.Manifold.union([plate, ...studs]));
  } else notes.push('No whole stud fits on the plate.');
  const plateW = plate.transform(mat);
  // the part keeps its own holes; bolts that go into the part cut it too
  let base = work;
  const deep = bolts.filter(b => b.intoPart);
  if (deep.length) {
    const sh = deep.map(b => keep(M.Manifold.cylinder(BIG, b.shank / 2, b.shank / 2, 32).translate([b.x, b.y, -BIG / 2])));
    base = keep(base.subtract(keep(keep(M.Manifold.union(sh)).transform(mat))));
  }
  const result = M.Manifold.union(base, plateW);
  trash.forEach(x => { if (x !== part && x !== result) try { x.delete(); } catch (e) {} });
  return { result, plate: plateW, drilled: null, layout: L, studs: fits.length, skipped, notes };
}

// Grid spots where a circle of radius r, with `margin` mm to spare, lies inside the polygons and clear of every bolt head.
function gridFits(L, polys, r, margin, bolts) {
  const fits = [];
  let skipped = 0;
  const bad = (x, y) => bolts.some(b => Math.hypot(b.x - x, b.y - y) < b.head / 2 + r + margin);
  for (let i = 0; i < L.nx; i++) for (let j = 0; j < L.ny; j++) {
    const x = L.x0 + L.fx + i * PITCH, y = L.y0 + L.fy + j * PITCH;
    let ok = pointInPolys(x, y, polys) && !bad(x, y);
    for (let k = 0; ok && k < 24; k++) { const t = 2 * Math.PI * k / 24; ok = pointInPolys(x + (r + margin) * Math.cos(t), y + (r + margin) * Math.sin(t), polys); }
    if (ok) fits.push([x, y]); else skipped++;
  }
  return { fits, skipped };
}

// Grid holes, drilled straight into the part from the face. Nothing is added, so the part keeps its thickness and outline.
function drillGrid(M, part, work, face, o, L, mat, outer, keep, trash, notes) {
  const UP = 0.1;                                      // start just above the face, so a slightly uneven face is still cut open
  const r = (o.holeD ?? 5.15) / 2, depth = o.holeDepth > 0 ? o.holeDepth + 0.01 : BIG;   // 0.01: no paper-thin skin when the depth is the part's thickness
  // where a hole may go: on the face, clear of the part's own holes and of bumps that are still there
  const avoid = [];
  if (o.autoHoles) for (const h of face.holes) avoid.push(keep(keep(cs(M, [h])).offset(o.clearance ?? 0.2, 'Round', 2, 48)));
  if (!o.flatten) for (const b of face.bosses) avoid.push(keep(cs(M, [b])));
  const region = avoid.length ? keep(outer.subtract(keep(M.CrossSection.union(avoid)))) : outer;
  const bolts = (o.bolts || []).map(b => ({ ...BOLTS[b.size] || BOLTS.M3, ...b }));
  const { fits, skipped } = gridFits(L, region.toPolygons(), r, 0.8, bolts);
  if (!fits.length) notes.push('No whole LEGO hole fits on the face.');
  const cuts = fits.map(([x, y]) => keep(M.Manifold.cylinder(depth + UP, r, r, 48).translate([x, y, -depth])));
  for (const b of bolts) {
    cuts.push(keep(M.Manifold.cylinder(BIG + UP, b.shank / 2, b.shank / 2, 32).translate([b.x, b.y, -BIG])));
    if (b.seat > 0) cuts.push(keep(M.Manifold.cylinder(b.seat + UP, b.head / 2, b.head / 2, 48).translate([b.x, b.y, -b.seat])));
  }
  let result, drilled = null;
  if (cuts.length) {
    const tool = keep(keep(M.Manifold.union(cuts)).transform(mat));
    result = work.subtract(tool);
    drilled = work.intersect(tool);
  } else result = work.translate([0, 0, 0]);
  trash.forEach(x => { if (x !== part) try { x.delete(); } catch (e) {} });
  return { result, plate: null, drilled, layout: L, studs: fits.length, skipped, notes };
}

// ---------- files ----------
export function parseSTL(buf) {
  const dv = new DataView(buf);
  if (buf.byteLength >= 84) {
    const n = dv.getUint32(80, true);
    if (84 + n * 50 === buf.byteLength) {
      const pos = new Float32Array(n * 9);
      for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) pos[9 * i + k] = dv.getFloat32(84 + 50 * i + 12 + 4 * k, true);
      return pos;
    }
  }
  const txt = new TextDecoder().decode(buf), out = [], re = /vertex\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)/g;
  let m;
  while ((m = re.exec(txt))) out.push(+m[1], +m[2], +m[3]);
  if (!out.length) throw new Error('That does not look like an STL file.');
  return Float32Array.from(out);
}

export function writeSTL(mesh) {
  const nt = mesh.tris.length / 3, buf = new ArrayBuffer(84 + nt * 50), dv = new DataView(buf);
  const head = 'LEGO-ified by pip.xrtech.dev';
  for (let i = 0; i < head.length; i++) dv.setUint8(i, head.charCodeAt(i));
  dv.setUint32(80, nt, true);
  for (let t = 0; t < nt; t++) {
    const o = 84 + 50 * t, n = triNormal(mesh, t);
    for (let k = 0; k < 3; k++) dv.setFloat32(o + 4 * k, n[k] || 0, true);
    for (let c = 0; c < 3; c++) { const i = mesh.tris[3 * t + c]; for (let k = 0; k < 3; k++) dv.setFloat32(o + 12 + 12 * c + 4 * k, mesh.verts[3 * i + k], true); }
  }
  return buf;
}
