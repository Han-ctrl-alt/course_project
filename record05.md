# 05　图片与 OCR 对照

年报文件名：分众传媒2025年年度报告.PDF

| 页码 | kind | 保留或跳过 | 原因 |
|---|---|---|---|
| 1 | logo | 跳过 | 封面顶部宽扁图形，判定为公司 logo，不含需要检索的产权关系信息 |
| 75 | text_image | 保留 | 图注为“公司与实际控制人之间的产权及控制关系的方框图”，包含持股比例和控制关系 |

## 裁剪图

![第 75 页产权图](data/images/分众传媒2025年年度报告/p75_1.png)

图注：公司与实际控制人之间的产权及控制关系的方框图。

相对 data 目录的 saved_path：images\分众传媒2025年年度报告\p75_1.png

## 文字核对

| 文件 | ocr_source | 含持股比例的文字摘录 |
|---|---|---|
| review.json | pdf-parser | 江南春 100% MediaGlobalGroupLimited 100% MediaGlobalManagementLimited 100% MediaManagementHoldingLimited 100% MediaManagementHongKongLimited 23.72% 分众传媒信息技术股份有限公司 |
| rapid.json | rapidocr | 江南春 100% MediaGlobalGroupLimited 100% MediaGlobal ManagementLimited 100% MediaManagementHoldingLimited 100% MediaManagementHongKongLimited 23.72% 分众传媒信息技术股份有限公司 |

公司名、空格、小数点和百分号的核对结果：两种 OCR 结果中的公司名称、持股比例和百分号基本一致。Rapid OCR 将 `MediaGlobalManagementLimited` 识别成了 `MediaGlobal ManagementLimited`，中间多了一个空格；其余数字和百分号没有明显错误。

识别文字能直接支持的结论：江南春通过多层公司持有分众传媒信息技术股份有限公司 23.72% 的股份，图中存在多层 100% 持股关系。

需回到原图核对的关系：江南春 → 100% → MediaGlobalGroupLimited → 100% → MediaGlobalManagementLimited → 100% → MediaManagementHoldingLimited → 100% → MediaManagementHongKongLimited → 23.72% → 分众传媒信息技术股份有限公司。
