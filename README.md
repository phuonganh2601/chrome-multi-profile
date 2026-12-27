# Chrome Multi-Profile Manager

Ứng dụng desktop đa nền tảng (**Windows 10/11** & **Ubuntu Linux**) xây dựng bằng **Python + PySide6 (Qt6)** để chạy đồng thời **tối đa 10 profile Chrome/Chromium thật**, gom toàn bộ cửa sổ trình duyệt vào **các Tab trong cùng một giao diện**, đồng bộ **Extension dùng chung từ Private GitHub Repository**, và hỗ trợ **Proxy riêng cho từng profile** (HTTP/HTTPS, SOCKS4/4a, SOCKS5, SSH có `user/pass`).

## Tính năng chính

- **Tối đa 10 Chrome Profile độc lập**: Mỗi profile có thư mục `--user-data-dir` riêng biệt (cookie, đăng nhập, cache hoàn toàn tách rời).
- **Nhúng cửa sổ Chrome thật thành các Tab**:
  - **Windows**: Nhúng trực tiếp bằng Win32 `SetParent` + đồng bộ HiDPI.
  - **Ubuntu (X11 & Wayland/XWayland)**: Tự động cấu hình `QT_QPA_PLATFORM=xcb` + `--ozone-platform=x11` và nhúng bằng `python-xlib` (`XReparentWindow`).
  - Có nút **↗️ Tách cửa sổ / ↙️ Gắn vào Tab** trên mỗi tab.
- **Thư mục Extension dùng chung & đồng bộ Private GitHub**:
  - Hỗ trợ nhập **GitHub Personal Access Token (PAT)** (mã hóa Fernet cục bộ, không ghi token vào `.git/config` hay log).
  - Nút **`⬇️ Pull GitHub & Reload All`**: tự động `git pull` bản mới nhất và reload extension trên toàn bộ profile đang chạy mà **không cần tắt trình duyệt**.
  - Hỗ trợ nút **Reload Extension riêng cho từng profile** và **Reload All**.
  - Tương thích **Google Chrome 137+** (đã bỏ cờ `--load-extension`) thông qua **CDP Pipe (`Extensions.loadUnpacked` / `Extensions.uninstall`)** trên cả Windows & Linux, kèm nút tải nhanh **Chrome for Testing** trong Settings.
- **Local Proxy Bridge riêng cho từng Profile**:
  - Hỗ trợ **Direct**, **HTTP**, **HTTPS**, **SOCKS4/4a**, **SOCKS5 (RFC 1929 user/pass)**, và **SSH Tunnel (`asyncssh` thuần Python có user/pass hoặc private key)**.
  - Không hiện popup hỏi mật khẩu proxy của Chrome, chống DNS leak.
  - Hỗ trợ **dán nhanh chuỗi proxy**, **kiểm tra IP & độ trễ**, và **đổi proxy nóng** ngay khi Chrome đang chạy.

## Cài đặt & Chạy từ Source Code

Yêu cầu: **Python 3.11+**, **Git**, và **Google Chrome / Chromium** (hoặc tải Chrome for Testing ngay trong phần Settings).

### Trên Ubuntu / Linux

```bash
# Cài thư viện hệ thống cần thiết cho Qt6 (nếu chưa có)
sudo apt update && sudo apt install -y python3-venv python3-pip git libxcb-cursor0 libegl1

# Cài đặt môi trường & thư viện Python
bash scripts/setup_linux.sh

# Khởi chạy chương trình
.venv/bin/python main.py
```

### Trên Windows 10 / 11 (Command Prompt / Double-click `.bat`)

```bat
REM Cài đặt môi trường & thư viện Python
scripts\setup_windows.bat

REM Khởi chạy chương trình (hoặc double-click scripts\run_windows.bat)
scripts\run_windows.bat
```

## Đóng gói thành file chạy độc lập

### Trên Ubuntu / Linux
```bash
bash scripts/build_linux.sh
# Kết quả: dist/ChromeMultiProfile/ChromeMultiProfile và dist/ChromeMultiProfile-linux-x64.tar.gz
```

### Trên Windows
```bat
scripts\build_windows.bat
REM Kết quả: dist\ChromeMultiProfile\ChromeMultiProfile.exe và dist\ChromeMultiProfile-windows-x64.zip
```

## Chạy bộ kiểm thử tự động

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v tests/
```
