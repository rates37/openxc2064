# Pad map (8×8 device)

- The device has 58 pads: 16 along the top and bottom, and 13 down each side.
- Slots run left to right along the north and south edges, and top to bottom down the east and west edges. A run of consecutive slots is a contiguous row of pads.
- A pad's edge is the edge it is drawn on. A corner cell has pads on two edges, e.g., `AA_IO0` and `AA_IO1` are the top of the west edge, while `AA_IO2` and `AA_IO3` start the north edge.
- In Python, `Fabric.pad_banks(edge="N")` returns the same list as the `N` column.

| slot | `N` (top) | `E` (right) | `S` (bottom) | `W` (left) |
| ---: | --------- | ----------- | ------------ | ---------- |
|    0 | `AA_IO2`  | `AH_IO0`    | `HA_IO0`     | `AA_IO0`   |
|    1 | `AA_IO3`  | `AH_IO1`    | `HA_IO1`     | `AA_IO1`   |
|    2 | `AB_IO0`  | `BH_IO0`    | `HB_IO0`     | `BA_IO0`   |
|    3 | `AB_IO1`  | `BH_IO1`    | `HB_IO1`     | `BA_IO1`   |
|    4 | `AC_IO0`  | `CH_IO0`    | `HC_IO0`     | `CA_IO0`   |
|    5 | `AC_IO1`  | `CH_IO1`    | `HC_IO1`     | `CA_IO1`   |
|    6 | `AD_IO0`  | `DH_IO0`    | `HD_IO0`     | `DA_IO0`   |
|    7 | `AD_IO1`  | `EH_IO0`    | `HD_IO1`     | `EA_IO0`   |
|    8 | `AE_IO0`  | `EH_IO1`    | `HE_IO0`     | `EA_IO1`   |
|    9 | `AE_IO1`  | `FH_IO0`    | `HE_IO1`     | `FA_IO0`   |
|   10 | `AF_IO0`  | `FH_IO1`    | `HF_IO0`     | `FA_IO1`   |
|   11 | `AF_IO1`  | `GH_IO0`    | `HF_IO1`     | `GA_IO0`   |
|   12 | `AG_IO0`  | `GH_IO1`    | `HG_IO0`     | `GA_IO1`   |
|   13 | `AG_IO1`  | —           | `HG_IO1`     | —          |
|   14 | `AH_IO2`  | —           | `HH_IO0`     | —          |
|   15 | `AH_IO3`  | —           | `HH_IO1`     | —          |
