# floorplan-3d

把 FreeCAD 平面圖（`.FCStd`）變成可漫步的 3D 空屋（單一 HTML）與標尺寸平面圖。

## 這是什麼

一個 MiniMax Code 外掛，內含一個 Skill 與整個引擎：

| 檔案 | 作用 |
|---|---|
| `engine/planfile.py` | 讀檔與輸入契約檢查 |
| `engine/fcstd_audit.py` | 審核：缺口、縫、未標記開口、封閉空間 |
| `engine/propose_unit.py` | 提案每戶設定檔，或重算房間種子 |
| `engine/build_house.py` | 幾何、光貼圖佈局、標尺寸平面圖 |
| `engine/bake.py` | 離線烘焙日照 |
| `engine/build_html.py` | 組版成單一 HTML |
| `engine/verify_dimensions.py` | 來源檔與模型的尺寸對照 |
| `check_package.py` | 確認沒有任何一戶的字詞留在引擎裡 |

每戶的資料（房間名稱、門窗尺寸、補牆、方位、補光與曝光）都在該戶的 `unit.json` 裡，引擎裡沒有任何一戶的資料。

## 安裝

```bash
git clone --depth 1 https://github.com/travisebill/floorplan-3d.git ~/.minimax/plugins/floorplan-3d
rm -rf ~/.minimax/plugins/floorplan-3d/.git
```

MiniMax Code 會自動辨識這個本機外掛。

## 使用

把平面圖檔交給 Agent，或直接說：

- 「這是景美 A5 的平面圖，幫我做 3D 空屋和標尺寸平面圖」
- 「用這個 FreeCAD 檔案做一個可以走進去看的空屋」

流程、該問使用者的決定與驗證關卡見 `skills/floorplan-3d/SKILL.md`。

## 需求

Python 3 與 numpy、scipy、Pillow、scikit-image。Node.js 只有在要修改瀏覽器（`engine/viewer/src`）時才需要。

## 範例

`skills/floorplan-3d/examples/jingmei-a5.unit.json` 是景美 A5 的設定檔。
