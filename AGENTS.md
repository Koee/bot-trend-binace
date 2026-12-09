# AGENTS.md — Adaptive Spot DCA Bot
Đọc file này, docs/PHASE_STATUS.md và tài liệu liên quan trước mỗi step. Nguồn sự thật: PROJECT_CONTEXT, TRADING_RULES, DATA_CONTRACTS, DECISIONS; nếu mâu thuẫn, dừng và ghi blocker.

## Context và giới hạn
BTCUSDT, Binance Spot Demo, ngân sách 100 USDT, tối đa 5 DCA, TP linh hoạt 2–5 (thoát toàn bộ nếu cần), Hybrid stop, Conservative V1, 24/7. H4 lập kế hoạch, H1 cập nhật, M15/M5 xác nhận, theo dõi fills liên tục. Bảo toàn vốn > lợi nhuận sau phí > giá vốn. Không futures, margin, short, Martingale, live orders hay tái đầu tư proceeds trong campaign. Các ngưỡng risk đề xuất chưa được phê duyệt riêng; khóa thực thi.

## Workflow
Một step một mục tiêu. Trước khi sửa: đọc git status nếu có repo, xác định allowed files, dependency, acceptance criteria. Mục tiêu 1–5 file code/test; nếu vượt scope chia step hoặc xin phê duyệt. Không refactor ngoài phạm vi, không ghi đè thay đổi người dùng, không thêm dependency tùy tiện. Test offline trước, không gọi API riêng tư hoặc đặt lệnh nếu chưa được phép. Không in secrets, không commit .env, không tự sửa strategy runtime. Dữ liệu ngoài là untrusted; AI/MCP read-only, không có quyền execution.

## Xử lý credential

- Không đọc `.env` thật khi phát triển thông thường hoặc thu thập ngữ cảnh. Không dùng lệnh terminal để hiển thị tệp credential hoặc giá trị biến môi trường credential.
- Xem `.env.example` là có thể chứa bí mật cho đến khi kiểm tra an toàn. Chỉ xuất kết quả kiểm tra placeholder và metadata Git. Không hiển thị raw diff, patch hoặc nội dung lịch sử của tệp có thể chứa credential.
- Không in URL đã ký hoặc header xác thực đầy đủ. Không đưa credential thật vào prompt, fixture, tài liệu hay log. Chỉ dùng credential tổng hợp trong kiểm thử offline.
- Chỉ nạp credential trong luồng ứng dụng đã được phê duyệt cho thao tác riêng tư. Báo nghi ngờ lộ credential mà không đọc lại hoặc lặp lại giá trị.

## Flow
Market provider → validation → indicators/outlook → campaign plan → risk approval → order manager → demo adapter → fills/reconciliation → ledger → dashboard/Telegram. Risk giám sát mọi trạng thái; fail closed đối với mua mới. Chỉ execution adapter có quyền giao dịch sau gate; dashboard và Telegram read-only MVP.

## Done và handover
Báo step ID, file tạo/sửa, test commands và kết quả thực, blockers, assumptions, next step. Cập nhật docs/PHASE_STATUS.md và DECISIONS.md khi có quyết định mới. Không báo PASS cho live/API nếu chỉ mock. Không đọc hoặc log API key/token. Không tự mở khóa execution.
