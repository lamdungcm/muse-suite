# Muse Suite

Bộ công cụ tự động hóa BlueStacks + HTTP cho Muse gồm:
- **Muse Suite Hub** (`src/hub/hub_app.py`): Trung tâm điều khiển, kiểm tra môi trường BlueStacks, sao lưu/xuất log chẩn đoán, và **tự động kiểm tra & cập nhật online qua GitHub Releases**.
- **Muse Tool (BlueStacks Auto)** (`src/muse-studio/`): Điều khiển nhiều luồng BlueStacks song song theo hàng đợi liên tục (tối đa 20 luồng), Urban VPN, TempMail (`mail.tm`) / Hotmail OAuth2, đọc OTP, đổi MK.
- **Outlook Inbox Viewer** (`src/inbox-viewer/`): Đọc hộp thư Hotmail/Outlook & trích xuất OTP.
- **Muse Registration Studio (HTTP)** (`src/muse-http/`): Đăng ký thuần HTTP với proxy Mihomo.

## Build & Phát hành cập nhật online

1. Build bản cài đặt đầy đủ + gói cập nhật online (`dist/MuseSuite-Update-v<Ver>.zip` + `manifest.json`):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_all.ps1 -Version "1.0.1" -SkipBlueStacksPayload -ReleaseNotes "Mo ta ban cap nhat"
   ```
2. Đẩy gói cập nhật lên GitHub Releases để các máy đang dùng tự cập nhật online:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish_update.ps1 -Version "1.0.1" -UpdateOnly -Notes "Tinh nang moi..."
   ```
