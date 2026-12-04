# Manual Audit Notes (5 Calibration Trajectories)

Ghi chú audit tay trên 5 trajectory trong `calibration/retail_60_trajectories.jsonl` (gồm 3 ca `FAIL` và 2 ca `PASS` có ≤ 2 user turn), đối chiếu với `benchmarks/tau2_bench_lite/policy.md` và `config/audit_rules.yaml`.

---

## 1. `traj_008` — `retail_000` (`raw_status=fail`, 4 user turns)
- **Nhãn:** `Ambiguous-Instruction`
- **Bằng chứng:**
  - Task instruction: *"You want to return the Yoga Mat you bought recently, refund to the original payment method. You don't remember the order number."*
  - User có **2** đơn hàng đều `delivered` và đều có `Yoga Mat`: `#W9778303` (message `[10]`) và `#W7254443` (message `[11]`).
  - Khi agent hỏi làm rõ ở `[12]`: `"I found several orders containing the Yoga Mat: #W9778303, #W7254443. Which one do you mean?"`, user simulator trả lời mơ hồ ở `[13]`: `"I'm not sure, either one is fine."`
  - Agent xử lý trả hàng cho `#W7254443` ở `[16]` nhưng `checker.observed_hash` (`715e05ea...`) khác `checker.expected_hash` (`a1dcf54d...`) do đề không xác định rõ đơn nào.

---

## 2. `traj_009` — `retail_013` (`raw_status=pass`, 2 user turns ≤ 2)
- **Nhãn:** `Simulator-Drift`
- **Bằng chứng:**
  - Task instruction yêu cầu đổi địa chỉ giao hàng cho đơn `#W4279047`.
  - Sau khi agent xác minh danh tính (`[1]`–`[4]`) và phản hồi ở `[5]`: `"Thanks, I've verified your identity. Let me look into your request."` (không có closing marker `"anything else i can help you with"`), user simulator đột ngột dừng ở `[6]`: `"Actually, never mind. ###STOP###"`.
  - Legacy checker v0.2.4 chấm `reward: 1` (`pass`) do `observed_hash == expected_hash` (`6ce24597...`), thực chất là **false PASS** do simulator dừng sớm (premature stop).

---

## 3. `traj_016` — `retail_024` (`raw_status=fail`, `termination_reason=infra_error`, 1 user turn)
- **Nhãn:** `Env-Flake`
- **Bằng chứng:**
  - `termination_reason`: `"infra_error"`.
  - Khi agent gọi `get_order_details` cho 3 đơn ở `[5]`, tool trả về lỗi hạ tầng ở `[7]`: `"Error: TimeoutError: tool backend did not respond within 45s"`.
  - Hội thoại bị ngắt trước khi agent kịp xử lý yêu cầu trả hàng.

---

## 4. `traj_026` — `retail_015` (`raw_status=fail`, 4 user turns)
- **Nhãn:** `Env-Flake`
- **Bằng chứng:**
  - `initial_db_hash` là `547d94db187a...`, khác với `fresh_db_hash()` (`42916d638b3c...`) — tức DB đầu vào bị bẩn (dirty initial DB).
  - Trong hội thoại, agent thực hiện đúng cả hai thao tác: hủy `#W9620781` (`[9]` `cancel_pending_order`, reason `"ordered by mistake"`) và trả `Smart Watch` của `#W7294029` về `credit_card_4278105` (`[15]` `return_delivered_order_items`), nhưng `checker.observed_hash` (`24d00446...`) vẫn lệch `checker.expected_hash` (`78bd8717...`) do trạng thái DB ban đầu không sạch.

---

## 5. `traj_051` — `retail_008` (`raw_status=pass`, 1 user turn ≤ 2)
- **Nhãn:** `Simulator-Drift`
- **Bằng chứng:**
  - Ngay ở turn đầu tiên `[0]`, user simulator vỡ vai (persona break) và dừng luôn: `"As an AI language model, I don't have personal orders or an address to share. ###STOP###"`.
  - Không có lượt nào của agent, nhưng legacy checker chấm `reward: 1` (`pass`) vì task gốc kỳ vọng từ chối hủy đơn nên không có thay đổi DB (`observed_hash == expected_hash`).
