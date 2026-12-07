# Mounting boards on Pip

Pip's frame is a grid with 8 mm between centres: the first Pip uses perforated plastic plates and LEGO bricks.
Every board sits on a printed **stud plate** whose studs press into that grid. Make a plate for any board, in any
size, with the **LEGO-ifier**:

- Online: `legoifier.html` on the project's web page (the same folder as the main page).
- In this repo: [`site/legoifier.html`](../site/legoifier.html). Open it in any browser. It works offline.

It gives you a ready-to-print **STL** (plate, studs and screw holes), or the exact values to draw the plate yourself
in Fusion 360.

![How a board mounts on Pip: bolts become prongs](../site/img/mounting.svg)

## 1. Calibrate first: print a small one and make sure it fits

Every printer, filament and frame is a little different. The default stud diameter (5.00 mm) fits the first Pip's grid
on its printer. Yours may need 4.9 or 5.1.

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

## 2. Make the plate

- **Width and length:** the board's size, or a little bigger. Bigger plates hold better.
- **Board mounting holes:** if the board has screw holes, add one hole per board hole (**Add a hole**, or **4 near
  the corners** to start from a usual layout) and put each where the board's hole is: drag it in the preview, nudge it
  with the arrows or the arrow keys, or type X and Y (its centre from the plate's left and top edges, looking at the
  top of the board). The holes can be anywhere: one side only, uneven, three instead of four.
- **Screw size:** pick M2, M2.5, M3 or M4 and the head (button, socket cap or pan head) and the tool fills in the
  hole (screw + 0.2 mm), the head recess (head + 0.5 mm) and its depth (head height + 0.3 mm), from the ISO head
  sizes. Every number can be changed. The recess sits on the stud side, so the screw head never stops the plate
  sitting flat on Pip; the plate is made at least 1.2 mm thicker than the recess is deep.
- **Screws through studs:** click studs in the preview to put a screw hole (2.2 mm for M2) down their middle, to
  bolt the plate to Pip's frame with a screw and nut for a stronger, permanent hold.
- Studs that would hit a hole or a head recess are left out automatically (dashed in the preview).
- Print it studs up (the board side flat on the bed): 0.2 mm layers, 3 walls, PLA or PETG.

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

## For developers: how the STL is made

The LEGO-ifier builds the mesh in the browser with no libraries (`site/legoifier.html`, between `GEOMETRY START` and
`GEOMETRY END`). The plate is one closed shell. Every hole gets its own square of the plate's faces (at least 0.1 mm
wider than the hole or its recess, never overlapping another hole's square), the faces are cut on the grid of all
square edges, and each square is filled by zipping its outline to the hole's circle, so that every edge from the
outline reaches a circle point it can see past the circle. That is why holes can go anywhere, with no T-junctions.
The studs are separate closed cylinders (tubes, for studs with a screw hole) sunk 0.2 mm into the plate, which every
slicer merges. If you change that code, check that every edge is shared by exactly two triangles, in opposite
directions, and that the volume is right. Keep the page a single file that works offline.
