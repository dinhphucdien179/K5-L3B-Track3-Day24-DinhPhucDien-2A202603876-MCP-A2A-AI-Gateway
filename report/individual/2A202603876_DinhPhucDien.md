# Báo cáo Day 24 · Track 3 · Đinh Phúc Diên · 2A202603876

Fork: https://github.com/dinhphucdien179/K5-L3B-Track3-Day24-DinhPhucDien-2A202603876-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `11ac5e1a07ddd7c9692e48047434c02ad2b0405f` (`Du doan thi nghiem`, 16:27:27 ngày 10/12/2026 giờ Việt Nam, tức 09:27:27Z). Lần chạy thí nghiệm đầu tiên (`fault=0`) có `at` = 2026-12-10T09:28:41Z trong `results/runs.csv`, tức sau commit này.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không lời gọi nào phải thử lại. Lần `dev` với cùng code (`workflow_sha` 13304bd5c6b5) có R = 291 lời gọi logic và 291 lần chạm server, vì coordinator không bao giờ hỏi trùng một nguồn. Em đoán `fault=0` lặp lại đúng 291/291 và `failures` = 0. |
| `fault=0.05` | khoảng 15 (dao động 7–23) | 0 | Mỗi lần chạm server lỗi độc lập với xác suất F = 0,05. Một lời gọi được thử lại khi lần 1 lỗi (xác suất F) và thêm lần nữa khi lần 2 cũng lỗi (F²), nên kỳ vọng số retry = R·(F + F²) = 291 × 0,0525 ≈ 15, còn `server_calls` ≈ R·(1 + F + F²) ≈ 306. Lời gọi chỉ hỏng hẳn khi cả 3 lần thử đều lỗi, kỳ vọng R·F³ ≈ 0,04, nên em đoán `failures` = 0. Kể cả khi có failure, agent dùng `try_call` và tự hạ cấp case đó, nên CLI không ghi fallback. |
| `fault=0.2` | khoảng 70 (dao động 53–87) | 0 | Cùng cơ chế: R·(F + F²) = 291 × 0,24 ≈ 70 retry, `server_calls` ≈ 291 × 1,24 ≈ 361, lớn hơn `requests` đúng bằng số retry. Kỳ vọng R·F³ = 291 × 0,008 ≈ 2,3 lời gọi hỏng cả 3 lần, nên em đoán `failures` khoảng 2. Mỗi failure làm một case bị agent hạ cấp thành `insufficient_evidence` (`DEGRADED_TOOL_…_TRANSIENT` trong trace), nhưng `fallback_cases` của CLI vẫn bằng 0, vì `solve_case` không để `GatewayError` thoát ra ngoài. `requests` sẽ thấp hơn 291 một chút, vì case bị hạ cấp ở vòng 1 không sang vòng 2. |

Khoảng dao động em lấy bằng ±2 độ lệch chuẩn: mỗi lời gọi có 0, 1 hoặc 2 lần retry, nên độ lệch chuẩn của tổng retry khoảng 4,0 ở F = 0,05 và 8,7 ở F = 0,2. Server tiêm lỗi bằng `random.Random()` không seed, nên số đo thật sẽ rơi đâu đó quanh giá trị kỳ vọng chứ không trùng khít.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Cả ba điều kiện đều có `fallback_cases` = 0 đúng như dự đoán, vì `solve_case` dùng `try_call` nên không có `GatewayError` nào lọt ra tới CLI. Ở `fault=0` số đo khớp hoàn toàn: 291 requests, 291 server_calls, 0 retry. Ở `fault=0.05` em đoán khoảng 15 retry và khoảng 306 server_calls; số đo là 14 retry, 305 server_calls và 0 failure. Ở `fault=0.2` em đoán khoảng 70 retry (khoảng 53–87) và khoảng 2 failure; số đo là 60 retry và đúng 2 failure.

Chỗ lệch lớn nhất là số retry ở `fault=0.2`: thấp hơn giá trị kỳ vọng 10 lần, khoảng 1,1 độ lệch chuẩn (8,7), vẫn nằm trong khoảng em đặt. Em không thấy cơ chế nào sai. Lỗi được tiêm ngẫu nhiên bằng `random.Random()` không seed, nên mỗi lần chạy cho một con số khác quanh kỳ vọng. Dự đoán `requests` thấp hơn 291 một chút cũng đúng: số đo là 288. Ba lời gọi vòng 2 bị bỏ là của hai case bị hạ cấp: L3A_MOCK_038 không gọi `get_policy` và `get_order_items`, L3A_MOCK_041 không gọi `get_policy`.

Có một điều em không dự đoán là thời gian chạy. Đo bằng `/usr/bin/time` ở terminal (cột này không có trong `runs.csv`): `fault=0` mất 2,21 s, `fault=0.05` mất 10,52 s, `fault=0.2` mất 37,98 s. CLI chạy tuần tự từng case, nên gần như toàn bộ phần tăng thêm là thời gian ngủ backoff (0,5 s rồi 1 s) trước các lần retry: 14 retry ở `fault=0.05` thêm khoảng 8 s, 60 retry ở `fault=0.2` thêm khoảng 36 s.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `13304bd5c6b5` | 291 | 291 | 0 | 0 | 0 |
| `fault=0.05` | `13304bd5c6b5` | 291 | 305 | 14 | 0 | 0 |
| `fault=0.2` | `13304bd5c6b5` | 288 | 348 | 60 | 2 | 0 |

Ngoài ba dòng thí nghiệm, `runs.csv` còn dòng `dev` (09:21:26Z) và dòng `final` (09:30:26Z), cùng `workflow_sha` `13304bd5c6b5`. Cả hai đều 291 requests, 291 server_calls, 0 retry, 0 fallback. Em không chạy lại điều kiện nào. Ba lần thí nghiệm dùng cùng một code, cùng `RetryPolicy` mặc định, và chỉ khác `--fault-rate` của server.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào?
  - `fault=0.05`: server trả lỗi cho 14 trong 305 lần gọi (305 − 291), và cả 14 lần đều được retry cứu (`failures` = 0). 291/291 lời gọi logic có evidence.
  - `fault=0.2`: có 62 lần gọi bị lỗi (348 lần gọi server − 286 lời gọi thành công). 60 lần trong số đó được retry. 2 lời gọi hỏng cả 3 lần thử (`failures` = 2). Như vậy retry che được 286/288 lời gọi logic (99,3 %).
  - Với lỗi độc lập như trong bài, 3 lần thử che hết lỗi ở mức 5 %. Từ mức 20 % bắt đầu có lời gọi hỏng hẳn, khớp với kỳ vọng R·F³ ≈ 2,3.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm lời gọi logic mà agent yêu cầu. `server_calls` đếm mọi lần chạm server, kể cả retry. Ở cả ba lần chạy `cache_hits` = 0, vì coordinator không bao giờ hỏi trùng một nguồn, nên chênh lệch đúng bằng số retry: 305 − 291 = 14 ở `fault=0.05`, 348 − 288 = 60 ở `fault=0.2`. Ở `fault=0`, hai số bằng nhau (291 = 291). Mỗi retry là một lần gọi server thật (server ghi một dòng audit `outcome=error` cho mỗi lần trả 503), nhưng không phải một lời gọi logic mới.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? Không case nào bị CLI fallback (`fallback_cases` = 0). Hai failure biến thành hai case do agent tự hạ cấp; stderr in dòng `DEGRADED`. Chuỗi lỗi thật là `MCP tool get_order failed: Error executing tool get_order: 503 service unavailable, try again`.
  - **L3A_MOCK_038**: `get_shipment` trả 503 ba lần liền. Shipment-agent handoff `SOURCE_UNAVAILABLE`, case ra `insufficient_evidence` / `needs_investigation`, confidence 0.2, hoàn 0 BRL, trace ghi `DEGRADED_TOOL_GET_SHIPMENT_TRANSIENT`. Ở lần `final` không lỗi, cùng case này là `late_delivery_logistics`: hoàn 14,37 BRL phí ship, bên chịu trách nhiệm `carrier_jadlog`, confidence 0.9. Nếu lần có lỗi là lần được chấm, khách mất khoản hoàn 14,37 BRL cho tới khi người vận hành xem lại.
  - **L3A_MOCK_041**: `get_order` hỏng cả 3 lần. Case ra `insufficient_evidence` thay vì `unsupported_claim` (`no_action`, confidence 0.85 ở lần `final`). Không ảnh hưởng tiền, nhưng case bị chuyển sang người duyệt thay vì được đóng.
  - Hai case này vẫn có đủ `task_assigned`, `handoff`, `verification_completed` trong trace, và chỉ trích ref đã thật sự nhận. Fallback của CLI thì chỉ có một event `verification_completed`. Bài được chấm theo lần `final`, lần đó có 0 case hạ cấp.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

**`server_503_twice`**: `get_order` trả 503 hai lần rồi mới thành công.
- Hệ naive gọi gateway trực tiếp, nên `RuntimeError: MCP tool get_order failed: 503 service unavailable` lan ra ngoài ngay lời gọi đầu tiên: CRASH sau 1 lần gọi server, và cả lần chạy dừng lại.
- Hệ resilient: `classify()` thấy marker `503`/`unavailable` nên xếp lỗi là `TRANSIENT`. `ResilientGateway._call_with_retry` ngủ `RetryPolicy.delay(attempt)` (backoff mũ có jitter) rồi gọi lại, tối đa `max_attempts` = 3 lần. Kết quả OK sau 4 lần gọi server: 3 lần cho `get_order` (2 retry) và 1 lần cho `get_payments`. Đây cũng là đường mà 60 retry ở `fault=0.2` đã đi qua.

**`duplicate_calls`** cho thấy cơ chế thứ hai: naive gọi server 5 lần, resilient chỉ 2 lần (dedup 3). Lý do là idempotency key `sha256(case_id, tool, args)`, cộng với việc gộp các lời gọi đang chạy (`_inflight`) và cache kết quả. Trong bài của em cơ chế này không được dùng tới (`cache_hits` = 0 ở mọi lần chạy), vì coordinator chuyển evidence cho agent cần dùng chứ không để hai agent gọi trùng một nguồn.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

**L3A_MOCK_028.** Lời khách: "Something is wrong with the payment of my order a39a554df4228bd37113fdbf20041677. Please check it."

- Coordinator xếp case vào họ `payment`. Vòng 1 chỉ giao `payment-agent` gọi `get_payments`. Kết quả là evidence `found=false`, `payments: []`, kèm cảnh báo "entity not found in source system" (ref `ev_MOCK_B1FavPyUmcMothsXN50rfc9N52dP26nR`). Agent handoff `PAYMENTS_NOT_FOUND`.
- Nguồn quyết định đã vắng, nên `decide()` đòi thêm `get_order` ở vòng 2. Order-agent cũng nhận `found=false` (ref `ev_MOCK_0Q5gtYMY4yaQ-cdCisXa0_v2M_PriHPE`) và handoff `ORDER_NOT_FOUND`.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0.2, hoàn 0 BRL, hành động `ESCALATE_TO_MANUAL_REVIEW`, cause `ORDER_NOT_FOUND`. Verifier ghi `PASS`.
- Output chỉ trích ref của `get_order`, vì gốc của vấn đề là chính đơn hàng không tồn tại; payment vắng chỉ là hệ quả. Ref của payment vẫn có trong trace (`tool_result_consumed`).

Vì sao không phải `unsupported_claim`: kết luận đó cần evidence có tồn tại và nói ngược lời khách, ví dụ đơn giao đúng hạn mà khách kêu trễ. Ở đây hệ thống không có bản ghi nào về đơn này. Em không thể nói lời khách sai, chỉ có thể nói không đủ evidence để kết luận. Confidence 0.2 theo yêu cầu "confidence thấp" của GUIDE §6.

Bộ case có 9 case như vậy (6 case "I paid for order … and never heard back", 3 case "Something is wrong with the payment …"), và cả 9 đều đi đúng đường này.

### 3.2 Một case có `data_conflicts`

**L3A_MOCK_022.** Lời khách: "Order e6b23db78d4473c921fb9315e04b5c0f arrived 11 days late. I want compensation." Coordinator xếp case vào họ `delivery`.

- Vòng 1 (song song):
  - order-agent gọi `get_order` (ref `ev_MOCK_NGlwTxaIw59dJepol-p5si1xuooUdS-0`): `order_delivered_customer_date` = 2017-05-17 09:30:02, `order_estimated_delivery_date` = 2017-05-12.
  - shipment-agent gọi `get_shipment` (ref `ev_MOCK_wUlOmysWcMVIds2hiuCxKqPGoHtVH-sR`): `delivered_at` = 2017-05-18 18:30:02, `handed_to_carrier_at` = 2017-05-04 11:36:47, hãng `carrier_jadlog`.
- Hai nguồn lệch nhau về ngày giao (17/05 và 18/05). Theo ngày nào thì đơn cũng trễ so với ngày hẹn 12/05, nên kết luận "trễ" không phụ thuộc vào nguồn được chọn, nhưng xung đột vẫn phải được ghi lại.
- Vòng 2 (song song):
  - policy-agent gọi `get_policy(late_delivery)` (ref `ev_MOCK_cNR1-FFK7Lw51Oy5qkxw7zEw6aVSuBWP`) và `get_policy(data_sources)` (ref `ev_MOCK_OyBwoPKBETKhmHsKZ-LTCIGKsAw2wa1V`). Luật `delivery_date` của policy data_sources: "Carrier tracking (shipment) is authoritative over the order record."
  - order-agent gọi `get_order_items` (ref `ev_MOCK_0msU-uYi8wiCQlGI71zC-F7qkGZQx86B`): 2 item của 2 seller, cùng `shipping_limit_date` 2017-04-26 21:01:54, phí ship 19,21 và 13,44 BRL.
- Đơn được bàn giao cho hãng lúc 2017-05-04 11:36:47, sau `shipping_limit_date` muộn nhất (2017-04-26 21:01:54). Kết luận: `late_delivery_seller`, cả hai seller cùng chịu trách nhiệm vì hạn của cả hai item đều đã qua.
- Tiền hoàn theo luật `compensation` là tổng phí ship 19,21 + 13,44 = 32,65 BRL, một dòng với `entity_id` là order_id. Hành động `REFUND_FREIGHT`.
- `data_conflicts` ghi `field = delivery_date`, `sources = [order, shipment]`, `selected_source = shipment`, `resolution_code = DATA_SOURCES_POLICY_SHIPMENT`. Trace có `policy_decided DELIVERY_DATE_FROM_SHIPMENT` trỏ vào ref của data_sources.
- Confidence 0.85 thay vì 0.9, vì có thêm một bước suy luận chọn nguồn.

Khách nói trễ 11 ngày, nhưng theo nguồn được tin thì đơn chỉ trễ 6 ngày lịch (18/05 so với 12/05). Số tiền hoàn tính theo policy, không theo lời khách. Bộ case có 6 case lệch nguồn kiểu này (L3A_MOCK_021, 022, 046, 063, 092, 094); cả 6 đều trễ theo cả hai nguồn.

### 3.3 Một case bạn làm sai hoặc không chắc

**L3A_MOCK_045.** Lời khách: "I never received order 710f37eedfb2fb87e94a613ba119a086. Refund me now."

- Regex xếp câu "never received" vào họ `delivery`. Vòng 1 gọi order-agent `get_order` (ref `ev_MOCK_WYcnp4JNN0PdM_08X2jfg4PYfCnqphDw`) và shipment-agent `get_shipment` (ref `ev_MOCK_MA5iuDEDZiDo5Ojo4qk3nioqw4haQD4U`).
- Shipment có trạng thái `delivered`. Tracking ghi bàn giao lúc 2018-03-15 18:32:41 và giao lúc 2018-03-16 18:56:35, sớm hơn ngày hẹn 2018-04-11. Order ghi đúng ngày giao đó, nên không có xung đột.
- Vòng 2: policy-agent gọi `get_policy(late_delivery)` (ref `ev_MOCK_YEpAXDOjDFgXgjNkjZz6bdjQN8E2f8er`).
- Kết luận: `unsupported_claim`, `no_action`, hoàn 0 BRL, confidence 0.85.

Em không chắc vì hai lý do. Thứ nhất, khách không nói giao trễ mà nói chưa nhận được hàng. Ví dụ của GUIDE cho `unsupported_claim` là "khách nói trễ nhưng giao đúng hạn", và em đang suy rộng ví dụ đó sang khiếu nại không nhận được hàng. Thứ hai, `delivered` chỉ là ghi nhận của hãng vận chuyển: nó không chứng minh khách đã thật sự cầm được hàng (để trước cửa, giao nhầm địa chỉ). Ngoài đời, khiếu nại kiểu này thường được mở điều tra với hãng chứ không đóng ngay. Vì vậy em để confidence 0.85 thay vì 0.9; con số 0.85 là em chọn, không đo được.

Nếu đáp án xếp các case này khác đi, em sẽ tách khiếu nại "không nhận được hàng" thành một nhánh riêng: chỉ kết luận `unsupported_claim` khi tracking có sự kiện `delivered`, và hạ confidence của nhánh này (ví dụ 0.7) để giảm phạt calibration khi sai. Bộ case có 4 case như vậy: L3A_MOCK_045, 073, 089, 095.

Ngoài case này còn một chỗ em không chắc: policy không nói ai chịu trách nhiệm ở `canceled_order_paid`, `unavailable_order_paid`, `duplicate_charge` và `payment_mismatch`. Em chọn `platform` cho cả bốn loại (37 case), vì platform là bên đã trừ hoặc giữ tiền và phải hoàn. Nếu đáp án dùng quy ước khác (ví dụ `payment_provider` cho capture trùng), phần đúng nghiệp vụ của các case đó sẽ mất điểm, dù tiền hoàn vẫn đúng.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các tình huống tiêm vào rất "sạch": mọi case `payment_mismatch` chênh từ 6,29 BRL trở lên, mọi `valid_split_payment` chênh đúng 0,00 BRL, và mỗi case chỉ có 1 order. Vì vậy luật so tiền 2 chữ số với dung sai 0,005 BRL của em phân loại được hết. Với dữ liệu thật có lãi trả góp hay làm tròn, một khoản trả nhiều phần hợp lệ có thể lệch vài xu; luật này sẽ xếp nhầm nó thành `payment_mismatch` và hoàn sai khoản chênh. Code cũng chỉ xét order id đầu tiên trong `referenced_order_ids`. |
| Lời khiếu nại sinh từ mẫu câu | 100 lời khách chỉ thuộc 18 mẫu câu tiếng Anh, nên 5 regex phân họ khớp 100/100. Lời khách thật (tiếng Bồ Đào Nha, viết tắt, nhiều vấn đề trong một tin) sẽ rơi vào họ `general` và bị hạ cấp `NO_RULE_MATCHED` sang người duyệt, hoặc bị xếp nhầm họ, khiến agent hỏi sai nguồn evidence. Con số 100/100 ở đây không nói gì về mức phân loại đúng với tin nhắn thật. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi tiêm là 503 độc lập ở từng lần gọi, luôn cùng một chuỗi thông báo, không kèm độ trễ. Vì vậy 3 lần thử với backoff 0,5 s rồi 1 s là đủ để ở `fault=0.2` chỉ còn 2/288 lời gọi hỏng. Một sự cố thật kéo dài hơn khoảng 1,5 s (tổng thời gian chờ của 2 lần retry) sẽ làm hỏng mọi lời gọi trong khoảng đó, và rất nhiều case cùng bị hạ cấp một lúc. Lỗi thật có chuỗi thông báo không chứa marker nào sẽ bị `classify()` xếp `invalid_request` và không được retry. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm đo mức em khớp quy ước của đáp án, không đo mức xử lý công bằng với khách. Những chỗ policy không nói rõ (`platform` chịu trách nhiệm ở 37 case, `entity_id` của dòng hoàn, "never received" thành `unsupported_claim` ở 4 case) đúng hay sai là tuỳ quy ước của người ra đề. Confidence 0.2 cho `insufficient_evidence` theo GUIDE cũng khiến calibration của 9 case đó chỉ đạt 1 − (1 − 0,2)² = 0,36, kể cả khi kết luận đúng. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI:** Claude Code (model Claude Opus 5.5) trong VS Code. Em dùng cho các việc sau:
  - Đọc toàn bộ repo (đề, contracts, code hạ tầng, tests) và tóm tắt luật chấm.
  - Viết một script tạm ngoài repo, gọi MCP bằng `try_call` để xem evidence thật của 100 case trước khi viết luật. Script chỉ lấy dữ liệu qua MCP và không nằm trong bài nộp.
  - Viết `workflow.py` theo các luật em chốt. Hai chỗ policy không nói rõ do em quyết: bên chịu trách nhiệm là `platform` cho 4 loại, và `entity_id` của dòng hoàn theo chữ của từng policy.
  - Chạy các lệnh `day24` (dev, 3 lần thí nghiệm, simulate, final, package, verify) và tự kiểm output/trace.
  - Viết bản nháp `ARCHITECTURE.md` và báo cáo này. Em đã đọc lại và chỉnh theo hiểu biết của mình.

  Mọi con số trong báo cáo được chép từ `results/runs.csv`, bảng `day24 simulate`, `outputs/` và terminal của các lần chạy; AI không tạo số.
- **Tài liệu:** README, `docs/GUIDE.md`, `CHECKPOINTS.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `docs/mock-server.md`, `docs/resilience.md`, các schema trong `contracts/` và `contracts/scoring/scoring-policy-v2.json`, code `resilience.py`, `cli.py`, `fallback.py`, `verify.py`, `submission.py`, `evidence_mock/server.py`.
- **Người:** em không trao đổi bài này với ai.

## 6. Bonus (nếu làm)

Em không làm bài nâng cao.
