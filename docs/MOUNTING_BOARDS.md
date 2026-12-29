# Mounting boards on Pip

Pip's frame is a grid with 8 mm between centres: the first Pip uses perforated plastic plates and LEGO bricks.
Every board sits on a printed **stud plate** whose studs press into that grid. Make a plate for any board, in any
size, with the **LEGO workshop**: one page with three tabs, **1 Calibrate** (start here), **2 Plates for boards**
(the LEGO-ifier) and **3 LEGO-ify a part**. A browser that has never calibrated opens on tab 1.

- Online: [pip.xrtech.dev/legoifier.html](https://pip.xrtech.dev/legoifier.html) (`#calibrate` opens tab 1,
  `#plates` tab 2).
- In this repo: [`site/legoifier.html`](../site/legoifier.html). Open it in any browser. It works offline.

It makes two kinds of plate, both as a ready-to-print **STL** or as the exact values to draw it yourself in Fusion 360:

- **Stud plates**: studs on top. They click into Pip's grid and carry a board.
- **Hole plates**: a grid of round holes, like Pip's frame, so stud parts click into them. Open the page with
  `legoifier.html#holes` to start there.

## Pip's standard sizes

Use these everywhere, in every part you draw, so every part fits every other part:

| What | Size | Why |
|---|---|---|
| Grid | **8.00 mm** between centres | LEGO's pitch |
| Holes (frame, hole plates, beams) | **5.15 mm** | The first Pip's frame. 4.8 mm holes are too tight on its printer |
| Studs | **5.10 mm** | What fits 5.15 mm holes on the first Pip's printer (4 dots on the standard stud strip) |
| Plate thickness | **3.2 mm** steps (one LEGO plate; 9.6 mm = a brick) | Parts stack level with LEGO |
| Stud height | 1.8 mm, on top of the plate | Not counted in the height: studs sink into the part above |
| Plate size | **n × 8 mm minus 0.1 mm** on each side (a 4-stud plate is 31.8 mm) | Plates side by side keep one grid and never rub |

Your printer may need a different stud or hole size: calibrate (below) and use your numbers everywhere instead.

![How a board mounts on Pip: bolts become prongs](../site/img/mounting.svg)

## 1. Calibrate first: print a small one and make sure it fits

Every printer, filament and frame is a little different. Pick **Stud plate** or **Hole plate** at the top of the page
first: each has its own strip. The defaults (5.10 mm studs, 5.15 mm holes) fit the first Pip on its printer.

1. In the LEGO-ifier, **Download calibration strip**. It is five snap-off tabs with one stud each: 4.80, 4.90, 5.00,
   5.10 and 5.20 mm. The dots count the size: 1 dot = smallest, 5 dots = largest. The sizes are fixed, so the dots
   mean the same thing on every standard strip, whenever you printed it. They sit on a thin handle beside each tab,
   below the face that touches the frame, so they never get in the way of the fit. The handle is also a grip for
   pulling the tab out.
2. Print it studs up.
3. Press each tab into a hole of your frame (or into the underside of a LEGO brick). The right one goes in with a
   firm push, stays put when you turn it upside down, and comes out by hand.
4. Under **Which tab fit?**, tap the button with the same number of dots. That sets **Stud diameter** (and the page
   remembers it). If every tab is too tight, pick **Bigger** under "Strip I printed" and print that strip (5.30 to
   5.70 mm, marked +); if every tab is too loose, print **Smaller** (4.30 to 4.70 mm, marked −). Between two tabs?
   Type the size in between, like 5.05.
5. Print the **2 × 2 test plate** to check the spacing too. If it fits, every plate you make with these settings
   will.

### Standing: studs and holes that print sideways

Plates print flat, but some parts print with their LEGO face standing up (a beam on its side, a bracket). A hole
whose axis lies along the bed comes out a little oval (the top of the circle sags) and a sideways stud is not quite
round either, so they need their own size. On tab 1, set **Which way will the LEGO surface print?** to **Standing**:
the strip then prints its five tabs standing on their edge, with the dots on a flat pad in front. Tap the dots that
fit as usual. The standing stud and hole sizes are kept apart from the flat ones (tab 2 shows all four in the
"Your sizes" bar), and **LEGO-ify a part** uses them by itself for any face that prints sideways (taking the model's
Z as up, as slicers do). Often the **bigger** strip suits standing holes. Without a standing size, sanding, clipping
or a heat gun is what makes those parts fit.

### Hole plates

For hole plates it is the same, with holes: the standard hole strip is five tabs, each one LEGO plate thick (3.2 mm)
with one hole, 4.95 to 5.35 mm (3 dots = 5.15 mm); bigger (+) is 5.45 to 5.85 mm and smaller (−) 4.45 to 4.85 mm.
Press a stud part you already use (or the stud 2 × 2 test plate) into each hole, and tap the dots that fit to set
**Hole diameter**.

## 2. Make the plate

- **Size:** in studs by default (LEGO sizes): the plate is that many 8 mm cells, minus the **edge gap** (0.1 mm) on
  each side, so plates laid side by side keep one grid. **12 × 22** is the size of the first Pip's frame. Switch to
  **In millimetres** for any other size: the grid is then centred on the plate. For a board, pick the board's size or
  a little bigger: bigger plates hold better.
- **Thickness:** 3.2 mm (one LEGO plate) by default; the − and + buttons step in whole plates. Stud plates get their
  studs on top of that.
- **Click any field** and the drawing shows what it changes, in orange. Thickness, stud height and the head recess
  show up in the side view under the drawing.
- **Board mounting holes:** if the board has screw holes, add one hole per board hole (**Add a hole**, or **4 near
  the corners** to start from a usual layout) and put each where the board's hole is: drag it in the preview, nudge it
  with the arrows or the arrow keys, or type X and Y (its centre from the plate's left and top edges, looking at the
  top of the board). The holes can be anywhere: one side only, uneven, three instead of four.
- **By spacing:** measure the distance between hole centres on the board (calipers) and type **Hole spacing X / Y**,
  then **＋ 4 holes at this spacing, centred**. A board with only **2 holes**: fill in just X (side by side), just Y
  (one above the other) or both (corner to corner) and press **＋ 2 holes**. Editing a spacing later resizes the
  pattern around its centre, so holes always stay exactly that far apart, whatever the plate size.
- **Screw size:** pick M2, M2.5, M3 or M4 and the head (button, socket cap or pan head) and the tool fills in the
  hole (screw + 0.2 mm), the head recess (head + 0.5 mm) and its depth (head height + 0.3 mm), from the ISO head
  sizes. Every number can be changed. The recess sits on the stud side, so the screw head never stops the plate
  sitting flat on Pip; the plate is made at least 1.2 mm thicker than the recess is deep.
- **Screws through studs:** click studs in the preview to put a screw hole (2.2 mm for M2) down their middle, to
  bolt the plate to Pip's frame with a screw and nut for a stronger, permanent hold.
- Studs that would hit a hole or a head recess are left out automatically (dashed in the preview).
- Print it studs up (the board side flat on the bed): 0.2 mm layers, 3 walls, PLA or PETG.

**Hole plates** work the same way: size, thickness and board mounting holes (grid holes in the way of a board hole
are left solid). Click grid holes in the preview to fill them in where you want solid plate.

## 3. Mount the board

Use whatever is in the drawer. The first Pip uses all three of these.

### Bolts as prongs (boards with screw holes)

It is the same idea as the standoffs in a computer case:

1. Push the bolts up through the plate from underneath, heads in the recesses. The heads end up trapped between the
   plate and the frame, and the bolts stick straight up like prongs.
2. Slide a **spacer** onto each prong: a nylon or brass spacer, a stack of nuts, or a short piece of drinking straw.
   The spacers leave room for the solder joints and pins on the underside of the board.
3. Drop the board onto the prongs.
4. A nut on each prong holds it down.
5. Press the plate into the frame.

<img src="img/cyd-standoffs.jpg" width="420" alt="The CYD touchscreen held on brass standoffs, bolted through printed mounts pressed into the perforated frame">

*The first Pip's screen: brass standoffs as the spacers, nuts on top, and black printed mounts pressed into the frame.*

### Hot glue (in a hurry, or no screw holes)

Leave out the board holes, print the plate, and glue the board straight onto it. Put the glue where the board has
nothing underneath, or add a few blobs as feet if there are solder joints in the way. It holds well, and peels off
with a little rubbing alcohol when you want the board back.

### Squishy TPU pads (optional)

If you are not in a rush, print small washers in TPU and put them between the plate and the board, or under the nuts.
They take up a little vibration and stop a bolt from cracking a board. Honestly, they do not add much: bolts and
spacers are plenty.

## Parts you already have: LEGO-ify a part

Old parts with the wrong studs, or no studs at all, do not need redrawing. Open
[LEGO-ify a part](https://pip.xrtech.dev/legoify-part.html) (`site/legoify-part.html`), load the STL, 3MF or OBJ and
click a flat face:

- **Remove what sticks up from the face** takes old studs and bumps off first (pick the flat face between them).
- **LEGO holes** go straight through the part itself. No plate is added, so its thickness and outline stay the same.
  Only whole holes are made: ones too close to the edge or to the part's own holes are left out. Type a **hole depth**
  to stop part-way (a hollow box, for example, so the far wall is not drilled too).
- **Studs** sit on a plate, because they need something flat to stand on. The next two points are about it.
- The plate is sized **in studs** (the same n x 8 mm minus 0.1 mm per side as every Pip part) or **in mm**, with
  +/- buttons, and sits in a corner of the face that you choose, then moves in 0.1 mm or 1 mm steps.
- **On top** adds the plate's thickness to the part. **Sunk in, flush** cuts that much out under the plate first, so
  the face stays at the same height.
- **Keep the part's holes open**: every hole or recess whose opening is on the face is cut through the plate, 0.2 mm
  bigger all round, so screws, heads and drivers still reach. Studs that would land on one are left out.
- **False bolts** cover screws the face does not show: a head-sized hole from the chosen depth up, and a shank hole
  down through the plate (and into the part, if ticked).
- **Keep this, and do another face** does a second face of the same part.

It uses your calibrated stud and hole sizes from the LEGO-ifier on the same browser. The model has to be a closed
solid; a slicer's "repair" fixes most that are not.

How it works: `site/legoify-core.js` (no DOM, so it runs in Node too) welds the triangles, grows the face from the
clicked triangle over neighbours within 1.5 degrees of it and 0.05 mm of its plane, traces the face's edge loops,
and tells holes from bumps by which way the surface goes across each inner loop. The frame is the smallest rectangle
around the outer loop (width = the longer side). The booleans are [Manifold](https://github.com/elalish/manifold)
(WASM), and the viewer is three.js, both loaded from jsDelivr at pinned versions, so unlike the LEGO-ifier this page
needs the internet.

## For developers: how the STL is made

The LEGO-ifier builds the mesh in the browser with no libraries (`site/legoifier.html`, between `GEOMETRY START` and
`GEOMETRY END`). The plate is one closed shell. Every hole gets its own square of the plate's faces (at least 0.1 mm
wider than the hole or its recess, never overlapping another hole's square), the faces are cut on the grid of all
square edges, and each square is filled by zipping its outline to the hole's circle, so that every edge from the
outline reaches a circle point it can see past the circle. That is why holes can go anywhere, with no T-junctions.
A hole plate is the same plate with every grid hole in the list (the squares are found with a sweep along x, so
plates with thousands of holes build in well under a second). The studs are separate closed cylinders (tubes, for studs with a screw hole) sunk 0.2 mm into the plate, which every
slicer merges. If you change that code, check that every edge is shared by exactly two triangles, in opposite
directions, and that the volume is right. Keep the page a single file that works offline.
