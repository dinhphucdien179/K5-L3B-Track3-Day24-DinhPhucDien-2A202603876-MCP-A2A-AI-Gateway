# Architecture Record · Day 24 · Track 3

Tài liệu này mô tả thiết kế của `src/student_agent/workflow.py` (một file duy nhất, vì
`workflow_sha` trong `results/runs.csv` chỉ băm file này, nên mỗi dòng số đo luôn trỏ đúng tới code
đã sinh ra nó). Hệ chạy bằng luật (rules-only, không LLM). Mọi dữ liệu đi qua MCP Evidence Gateway.
Tiền hoàn, bên chịu trách nhiệm và hành động lấy theo nội dung `get_policy`.

## 1. System overview

```text
inputs/<case_id>.json ──► CLI (day24 run): case_received
                              │
                              ▼
   Coordinator: classify_claim(customer_message) ─► họ khiếu nại (6 họ, regex)
                              │
        ┌──── vòng k = 1..4 ──┴────────────────────────────────────────────┐
        │ decide(họ, evidence đã có) ─► danh sách nguồn còn thiếu           │
        │ task_assigned ─► agent sở hữu tool (song song bằng asyncio.gather) │
        │ agent: gateway.try_call ─► ResilientGateway ─► MCP server          │
        │        tool_result_consumed (mỗi evidence) ─► handoff về coordinator│
        └──── lặp tới khi decide() không cần thêm nguồn ─────────────────────┘
                              │
                              ▼
   decide() ─► primary_issue (hoặc insufficient_evidence / không luật nào khớp)
                              │
                              ▼
   Policy agent: resolve() ─► refund_lines, responsible_parties, actions (policy_decided)
                              │
                              ▼
   Verifier: 10 invariant ─► PASS, hoặc hạ cấp (verification_completed)
                              │
                              ▼
   CLI: validate schema, ghi outputs/<case_id>.json, case_finalized
```

Em chia lời khách thành 6 họ khiếu nại. Mỗi họ có danh sách nguồn mà coordinator hỏi ở vòng đầu:

| Họ | Dấu hiệu trong lời khách | Vòng 1 | Vòng 2 (chỉ khi cần) |
|---|---|---|---|
| `refund` | "haven't received my refund", "where is the refund" | `get_refunds` | `get_policy(refund_sla)` |
| `canceled` | "canceled" kèm "charged"/"money"/"card" | `get_order` ‖ `get_payments` | `get_policy(refund)` |
| `unavailable` | "out of stock", "unavailable" | `get_order` ‖ `get_order_items` ‖ `get_payments` | `get_policy(refund)` (+ `get_seller` nếu có item) |
| `delivery` | "late", "promised date", "never received" | `get_order` ‖ `get_shipment` | `get_policy(late_delivery)` + `get_order_items` khi trễ + `get_policy(data_sources)` khi lệch nguồn |
| `payment` | "charged twice/more", "double charge", "more than one charge"… | `get_payments` | `get_policy(payments)` + `get_order_items` khi không có cặp trùng |
| `general` | không khớp họ nào | `get_order` | không có |

Nguồn quyết định trả `found=false` thì coordinator hỏi thêm `get_order` (nếu chưa có). Ref
`found=false` của `get_order` là bằng chứng của sự vắng mặt, case kết luận `insufficient_evidence`.
Không gọi tool "cho đủ bộ": nguồn nào chỉ cần ở một nhánh thì chỉ được hỏi khi nhánh đó xảy ra.
Trên bộ 100 case, lần chạy `dev` có 94 case cần 2 vòng và 6 case cần 1 vòng (đếm thuộc tính
`round` trong `traces/trace.jsonl`).

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Tool được gọi | Output/handoff |
| --- | --- | --- | --- | --- |
| Coordinator | `case` (lời khách, `referenced_order_ids`, `received_at`) | Phân họ khiếu nại; quyết định vòng sau cần nguồn nào; chạy `decide()` ra `primary_issue`; ghép output | Không gọi tool | `task_assigned` (`LOOKUP_ORDER`, `CHECK_PAYMENTS`, `CHECK_SHIPMENT`, `CHECK_REFUNDS`, `LOOKUP_POLICY`, `APPLY_<RULE>`, `VERIFY_OUTPUT`) |
| Order/item | `order_id` | Đơn có tồn tại không, `order_status`, các mốc giờ, item (giá, phí ship, `shipping_limit_date`, seller) | `get_order`, `get_order_items`, `get_seller` | `handoff` `ORDER_FOUND` / `ORDER_NOT_FOUND` / `SOURCE_UNAVAILABLE` |
| Payment | `order_id` | Các capture, nhóm theo `authorization_id` | `get_payments` | `handoff` `PAYMENTS_FOUND` / `PAYMENTS_NOT_FOUND` / `SOURCE_UNAVAILABLE` |
| Shipment | `order_id` | `shipment_id`, `carrier_id`, giờ bàn giao, ngày giao theo hãng vận chuyển | `get_shipment` | `handoff` `SHIPMENT_FOUND` / `SHIPMENT_NOT_FOUND` / `SOURCE_UNAVAILABLE` |
| Refund | `order_id` | Refund, trạng thái, `requested_at`, `failure_reason` | `get_refunds` | `handoff` `REFUNDS_FOUND` / `REFUNDS_NOT_FOUND` / `SOURCE_UNAVAILABLE` |
| Policy | topic; `primary_issue` đã quyết | Lấy policy của topic; áp luật ra tiền hoàn, bên chịu trách nhiệm, hành động; chọn nguồn tin cậy khi lệch | `get_policy` | `policy_decided` (mã luật, ref policy); `handoff` `POLICY_FOUND` / `RULE_APPLIED` / `RULE_NOT_APPLICABLE` |
| Verifier | output nháp + evidence của case | Kiểm 10 invariant ở mục 6; không qua thì hạ cấp | Không gọi tool | `verification_completed` `PASS` / `DOWNGRADED_<CHECK>` / `DEGRADED_<REASON>` |

Quyền gọi tool nằm ở bảng `AGENT_OF_TOOL` trong code. Mỗi tool thuộc đúng một agent, và coordinator
chia nguồn cần lấy cho agent sở hữu tool đó, nên không agent nào gọi được tool của miền khác.
`get_customer` và `get_product` không cấp cho agent nào, vì 11 loại vấn đề không cần chúng, và hồ
sơ khách là dữ liệu cá nhân.

## 3. Giao tiếp giữa các agent

**Message envelope.** Coordinator giao việc bằng một `task_assigned` (`target`, `decision_code`,
`attributes = {claim_family, round}`) cùng danh sách khoá nguồn, ví dụ `get_order`,
`get_policy:late_delivery`, `get_seller:<id>`. Agent trả về evidence theo từng khoá (`data`,
`evidence_ref`, `domain`), ghi một `tool_result_consumed` cho mỗi evidence, rồi `handoff` một mã tóm
tắt. Kết luận của policy agent đi qua `policy_decided` (mã luật kèm ref của policy đã áp).

**Correlation.** Mọi lời gọi gateway mang `case_id` của case đang xử lý, và `case_id` nằm trong
idempotency key. Mọi trace event cũng mang `case_id`. Trạng thái của một case (`CaseRun`) chỉ sống
trong một lần gọi `solve_case`; CLI gọi `forget_case` sau mỗi case.

**Điều kiện handoff.** Agent handoff khi mọi tool của nó trong vòng đã trả lời. `*_FOUND` khi mọi
evidence có `found` khác `false`; `*_NOT_FOUND` khi có evidence `found=false`; `SOURCE_UNAVAILABLE`
khi `try_call` không lấy được evidence. Coordinator chỉ mở vòng mới khi `decide()` còn nguồn chưa có.
Một vòng có `SOURCE_UNAVAILABLE` thì dừng điều tra và hạ cấp (mục 5).

**Timeout.** Dùng `RetryPolicy` mặc định của `resilience.py`, không đổi: `call_timeout` 60 s mỗi lần
thử, tối đa 3 lần, backoff 0,5 s rồi 1 s (±25 % jitter). Các tool trong cùng một vòng chạy song song,
nên thời gian chờ backoff của chúng chồng lên nhau.

**Tránh vòng lặp.** `decide()` là hàm thuần và chỉ đòi nguồn chưa có trong evidence. Mỗi vòng hoặc
thêm đủ các nguồn đó, hoặc case bị hạ cấp. Vì vậy số vòng luôn hữu hạn; `MAX_ROUNDS = 4` là chốt
chặn thêm (vượt thì hạ cấp `ROUND_LIMIT`). Không agent nào gọi agent khác, chỉ coordinator giao việc.

## 4. Evidence lifecycle

1. **Validate.** `mcp_gateway.EvidenceGateway` kiểm mọi response theo
   `mcp-evidence-response-v1`. Response sai contract thành lỗi `invalid_response` và không bao giờ
   tới agent.
2. **Lưu.** Với mỗi evidence nhận được, `CaseRun` lưu `data[key]`, `refs[key] = evidence_ref` và
   `domains[evidence_ref] = domain`, rồi agent ghi ngay `tool_result_consumed` với ref đó. Mọi ref
   có trong output vì thế đều đã có `tool_result_consumed` cùng case.
3. **Map vào kết luận.** `CITED_SOURCES[primary_issue]` liệt kê các miền mà kết luận dựa vào
   (theo GUIDE §2); thêm ref của policy đã áp, và ref `data_sources` nếu có xử lý lệch nguồn. Chỉ
   các ref này vào `evidence_refs`. Evidence đã dùng để loại trừ nhánh khác vẫn có trong trace,
   nhưng không bị trích. `insufficient_evidence` trích ref `found=false` của `get_order`.
4. **Không dùng lại giữa các case.** Không có biến module nào giữ evidence. Cache idempotency của
   `ResilientGateway` có `case_id` trong khoá và bị xoá bằng `forget_case`. Ref không bao giờ bị tự
   tạo hay sửa.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429. Chuỗi lỗi thật quan sát ở lần `fault=0.2`: `MCP tool get_order failed: Error executing tool get_order: 503 service unavailable, try again` | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60 s (`resilience.py`). Marker `503`, `unavailable`, `try again` có sẵn đã khớp, nên không sửa `TRANSIENT_MARKERS`. | Agent dùng `try_call`, nhận `ToolOutcome(ok=False)` rồi handoff `SOURCE_UNAVAILABLE`. Coordinator hạ cấp: `insufficient_evidence` / `needs_investigation`, confidence 0.2, hoàn 0, `ESCALATE_TO_MANUAL_REVIEW` (`fallback.insufficient_evidence_output`), chỉ trích ref đã nhận. CLI không phải fallback cả case. | `verification_completed` `DEGRADED_TOOL_<TOOL>_TRANSIENT`; stderr in `DEGRADED <case_id>: …` |
| Entity không tồn tại (server trả `found=false`) | Không: đây là evidence bình thường | Là bằng chứng của sự vắng mặt: kết luận `insufficient_evidence` và trích ref `found=false` | `handoff` `*_NOT_FOUND`; `verification_completed` `PASS`, cause `ORDER_NOT_FOUND` |
| Lỗi `not_found` / `invalid_request` (entity ngoài scope, sai topic) | Không: cache âm theo idempotency key | Hạ cấp như dòng đầu | `DEGRADED_TOOL_<TOOL>_NOT_FOUND` / `_INVALID_REQUEST` |
| Response sai evidence contract | Không | Hạ cấp như dòng đầu, không dùng dữ liệu đó | `DEGRADED_TOOL_<TOOL>_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: bài chạy rules-only, không gọi LLM | Không có | Không có |
| Source conflict (ngày giao trên `order` khác trên `shipment`) | Không | Gọi `get_policy(data_sources)`. Luật `delivery_date` nói "Carrier tracking (shipment) is authoritative" nên dùng ngày của shipment, ghi `data_conflicts` `{field: delivery_date, sources: [order, shipment], selected_source: shipment}`, confidence giảm còn 0.85. Hai nguồn cho cùng kết luận trễ/không trễ thì không cần chờ luật mới kết luận (vẫn ghi xung đột); cho kết luận khác nhau thì phải có luật trước. Lệch ở trường mà policy không có luật (giờ bàn giao, `shipping_limit_date`) thì hạ cấp `NO_RULE_MATCHED`. | `policy_decided` `DELIVERY_DATE_FROM_SHIPMENT` kèm ref `data_sources` |
| Invalid specialist result | Không | Evidence không khớp luật nào của họ khiếu nại (ví dụ khách kêu đơn huỷ mà `order_status` khác `canceled`) thì hạ cấp `NO_RULE_MATCHED`. Policy thiếu khoá luật cần dùng thì `POLICY_RULE_MISSING`. Verifier phát hiện vi phạm thì `DOWNGRADED_<CHECK>`. Không bao giờ đoán hay "sửa cho đẹp". | `verification_completed` `DEGRADED_NO_RULE_MATCHED` / `DEGRADED_POLICY_RULE_MISSING` / `DOWNGRADED_<CHECK>` |

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`). Retry luôn có giới hạn
và idempotent theo `(case_id, tool, args)`. Evidence thiếu không bao giờ bị thay bằng dữ liệu đoán.

## 6. Verification invariants

Verifier là hàm `verify()`, chạy trước khi trả output, không gọi tool. Kiểm lần lượt:

1. **Schema**: output qua `l3a-output-v2` (`trace.contracts.validate_output`). Nhờ vậy lỗi schema
   thành một case bị hạ cấp, thay vì `ContractError` làm dừng cả lần chạy 100 case.
2. **Evidence ownership + claim linkage**: mọi ref trong output là ref nhận được trong chính case này,
   nên cũng đã có `tool_result_consumed`.
3. **Đủ evidence bắt buộc**: các miền GUIDE §2 yêu cầu cho `primary_issue`, cộng `policy`, đều có
   trong ref được trích (so bằng trường `domain` của envelope).
4. **Money totals**: mọi `amount_brl` ≥ 0 và Σ `refund_lines` = `recommended_refund_brl` (làm tròn
   2 chữ số, dung sai 0,005).
5. **Status ↔ refund**: `no_action` thì không có tiền hoàn và không có dòng hoàn.
6. **Status ↔ action**: `action_required` thì có ít nhất một hành động.
7. **Insufficient evidence**: phải đi với `needs_investigation`, hoàn 0, confidence ≤ 0,3.
8. **Entity scope**: mọi id trong `affected_entities` (order, item, seller, payment reference,
   shipment) có trong evidence `found=true` của case.
9. **Responsibility**: seller chịu trách nhiệm thì `party_id` có trong `seller_ids`; logistics chịu
   trách nhiệm thì `party_id` = `carrier_id` của shipment.
10. **Confidence bounds**: confidence ∈ [0, 1]. Mức 0,9 khi luật rõ và evidence đủ; 0,85 khi phải xử
    lý lệch nguồn hoặc khi kết luận `unsupported_claim`; 0,2 cho `insufficient_evidence` và mọi case
    hạ cấp. Lý do chọn mức: calibration = 1 − (đúng − confidence)², nên confidence nên bằng xác suất
    kết luận đúng.

Không qua một check thì output bị thay bằng `insufficient_evidence_output` (chỉ giữ ref hợp lệ của
case), và `verification_completed` ghi `DOWNGRADED_<CHECK>`.

## 7. Reproducibility

- **Môi trường**: conda env `AI20k`, Python 3.12.13; `pip install -e ".[dev]"` cài mcp 2.3.0,
  httpx2 2.16.0, jsonschema 4.26.0, python-dotenv 1.2.4, ruff 0.17.6, kaggle 2.2.5. Không cài nhóm
  `llm`; `LLM_PROVIDER` để trống.
- **Dữ liệu**: `sh scripts/download_data.sh` → `OK: l3a / olist-v2 / 100 cases`. `build-world` tự
  kiểm mã băm của world, nên dữ liệu dựng lại luôn giống nhau.
- **Concurrency**: CLI chạy tuần tự từng case. Trong một case, các tool cùng vòng chạy song song bằng
  `asyncio.gather` (tối đa 3 lời gọi đồng thời). Retry dùng `RetryPolicy` mặc định, không đổi giữa
  các lần đo.
- **Tất định**: không LLM, không random trong `workflow.py`; list trong output giữ thứ tự evidence
  và bỏ trùng bằng `dict.fromkeys`. Cùng dữ liệu thì ra cùng kết luận. Chỉ `evidence_ref` khác nhau
  giữa các lần chạy, vì server cấp ref mới cho mỗi lời gọi. Ở `--fault-rate` > 0, server tiêm lỗi
  bằng `random.Random()` không seed, nên số retry dao động giữa các lần chạy.
- **Lệnh**: `day24 mock-server [--fault-rate F]` (terminal riêng) → `day24 run --note "<điều kiện>"`
  → `day24 validate` → `day24 package` → `day24 verify --mssv 2A202603876`.
- **Bí mật**: `MCP_API_KEY` chỉ nằm trong `.env` (đã gitignore). Không ghi key, prompt hay dữ liệu
  cá nhân vào output, trace hay tài liệu này.
