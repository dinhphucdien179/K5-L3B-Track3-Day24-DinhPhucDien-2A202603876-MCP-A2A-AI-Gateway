# Báo cáo Day 24 · Track 3 · Đinh Phúc Diên · 2A202603876

Fork: https://github.com/dinhphucdien179/K5-L3B-Track3-Day24-DinhPhucDien-2A202603876-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không lời gọi nào phải thử lại. Lần `dev` với cùng code (`workflow_sha` 13304bd5c6b5) có R = 291 lời gọi logic và 291 lần chạm server, vì coordinator không bao giờ hỏi trùng một nguồn. Em đoán `fault=0` lặp lại đúng 291/291 và `failures` = 0. |
| `fault=0.05` | khoảng 15 (dao động 7–23) | 0 | Mỗi lần chạm server lỗi độc lập với xác suất F = 0,05. Một lời gọi được thử lại khi lần 1 lỗi (xác suất F) và thêm lần nữa khi lần 2 cũng lỗi (F²), nên kỳ vọng số retry = R·(F + F²) = 291 × 0,0525 ≈ 15, còn `server_calls` ≈ R·(1 + F + F²) ≈ 306. Lời gọi chỉ hỏng hẳn khi cả 3 lần thử đều lỗi, kỳ vọng R·F³ ≈ 0,04, nên em đoán `failures` = 0. Kể cả khi có failure, agent dùng `try_call` và tự hạ cấp case đó, nên CLI không ghi fallback. |
| `fault=0.2` | khoảng 70 (dao động 53–87) | 0 | Cùng cơ chế: R·(F + F²) = 291 × 0,24 ≈ 70 retry, `server_calls` ≈ 291 × 1,24 ≈ 361, lớn hơn `requests` đúng bằng số retry. Kỳ vọng R·F³ = 291 × 0,008 ≈ 2,3 lời gọi hỏng cả 3 lần, nên em đoán `failures` khoảng 2. Mỗi failure làm một case bị agent hạ cấp thành `insufficient_evidence` (`DEGRADED_TOOL_…_TRANSIENT` trong trace), nhưng `fallback_cases` của CLI vẫn bằng 0, vì `solve_case` không để `GatewayError` thoát ra ngoài. `requests` sẽ thấp hơn 291 một chút, vì case bị hạ cấp ở vòng 1 không sang vòng 2. |

Khoảng dao động em lấy bằng ±2 độ lệch chuẩn: mỗi lời gọi có 0, 1 hoặc 2 lần retry, nên độ lệch chuẩn của tổng retry khoảng 4,0 ở F = 0,05 và 8,7 ở F = 0,2. Server tiêm lỗi bằng `random.Random()` không seed, nên số đo thật sẽ rơi đâu đó quanh giá trị kỳ vọng chứ không trùng khít.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
