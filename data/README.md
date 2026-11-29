# Data: BCI Competition IV 2a

Recorded by the Institute for Knowledge Discovery (Laboratory of Brain-Computer Interfaces), Graz University of Technology, for [BCI Competition IV](https://www.bbci.de/competition/iv/).

| Path | Content |
|---|---|
| `desc_2a.pdf` | Official description of the data set (recording setup, trial timing, event codes) |
| `true_labels/AxxT.mat`, `AxxE.mat` | Class labels for every trial (`classlabel`, 288 × 1, values 1–4 = left hand / right hand / feet / tongue) |
| `BCICIV_2a_gdf/` | Raw recordings `A01T.gdf` … `A09E.gdf` (not in git, see below) |

## Getting the recordings

The 18 `.gdf` files (~605 MB) are not stored in the repository. Download `BCICIV_2a_gdf.zip` from this repository's [Releases](https://github.com/WeiyaoHu/EEGNet-on-FPGA/releases) page, or from the [BCI Competition IV site](https://www.bbci.de/competition/iv/#download), and unzip it here:

```text
data/
  BCICIV_2a_gdf/
    A01T.gdf  A01E.gdf  …  A09T.gdf  A09E.gdf
  true_labels/
  desc_2a.pdf
```

Then point `DATA_DIR` / `GDF_DIR` / `ROOT` and `LABEL_DIR` at the top of each script to these folders.

## Citation

If you use this data, cite the data set description:

C. Brunner, R. Leeb, G. R. Müller-Putz, A. Schlögl, G. Pfurtscheller. *BCI Competition 2008 – Graz data set A.* Institute for Knowledge Discovery, Graz University of Technology, 2008.
