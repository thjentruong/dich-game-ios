# Hướng dẫn Build file `.ipa` và Cài lên iPhone từ Windows (Không cần máy Mac)

Dự án đã cấu hình sẵn **GitHub Actions** chạy trên máy chủ macOS miễn phí của GitHub để tự động đóng gói thành file `GameScreenTranslator.ipa`, sau đó bạn cài thẳng vào iPhone bằng **Sideloadly** (miễn phí trên Windows).

> **An toàn API Key**: File `.gitignore` đã chặn sẵn `data/config.json`, nên API Key Google AI Studio trên máy Windows của bạn **không bao giờ bị đẩy lên GitHub**.

---

## Bước 1: Đẩy code lên GitHub để tự động Build file `.ipa`

1. Tạo một repository mới trên [GitHub](https://github.com/new) (để **Private** hoặc **Public** đều được).
2. Mở PowerShell tại thư mục dự án (`c:\Users\PC\Desktop\app dịch màn hình iphone`) và chạy:
   ```powershell
   git init
   git add .
   git commit -m "Add iOS Game Screen Translator app"
   git branch -M main
   git remote add origin https://github.com/<TEN_TAI_KHOAN>/<TEN_REPO>.git
   git push -u origin main
   ```
3. Mở tab **Actions** trên GitHub repo của bạn → chọn workflow **Build iOS Unsigned IPA** (nếu chưa tự chạy thì bấm **Run workflow**).
4. Đợi khoảng 2–3 phút build xong → kéo xuống mục **Artifacts** → tải file **`GameScreenTranslator-iOS-IPA.zip`** về Windows và giải nén để lấy **`GameScreenTranslator.ipa`**.

---

## Bước 2: Cài `GameScreenTranslator.ipa` lên iPhone (qua Sideloadly trên Windows)

1. Cài **iTunes** (bản trực tiếp từ Apple, không dùng Microsoft Store) và tải **[Sideloadly](https://sideloadly.io/)** trên Windows.
2. Cắm iPhone vào máy tính bằng cáp USB → bấm **Tin cậy (Trust)** trên màn hình iPhone.
3. Mở **Sideloadly**:
   - Kéo thả file **`GameScreenTranslator.ipa`** vào khung IPA.
   - Nhập **Apple ID** của bạn (tài khoản Apple miễn phí bình thường, dùng được 7 ngày rồi Sideloadly tự làm mới qua Wi-Fi).
   - Bấm **Start** → đợi cài xong vào màn hình chính iPhone.
4. Trên iPhone, vào **Cài đặt (Settings) → Cài đặt chung (General) → Quản lý VPN & Thiết bị (VPN & Device Management)** → chọn Apple ID của bạn → bấm **Tin cậy (Trust)**.
   - Nếu iPhone chạy iOS 16+, bật thêm **Chế độ nhà phát triển (Developer Mode)** trong *Cài đặt → Quyền riêng tư & Bảo mật → Chế độ nhà phát triển* (máy khởi động lại 1 lần).

---

## Bước 3: Cách dùng app dịch màn hình game trên iPhone

1. Mở app **Dịch Game AI** trên iPhone.
2. Dán **Google AI Studio API Key** → bấm **Thử Key** (hoặc **↻ Tải model**).
3. Chọn cặp ngôn ngữ (mặc định **Tiếng Anh → Tiếng Việt**) và đặt **Tên Game Profile**.
   - *Mẹo*: Nếu bạn đã dịch nhiều trên Windows, có thể bấm **Xuất JSON (cho iOS)** ở bản Windows, gửi file `.json` qua iPhone rồi vào mục **Cache → nút Nhập (↓)** trên app iPhone để nạp toàn bộ từ điển sẵn có!
4. Bấm **1. Bật cửa sổ PiP** → hộp nổi dịch sẽ hiện ra.
5. Bấm **2. Ghi màn hình** → chọn **Dịch Game Screen Capture** → **Bắt đầu truyền phát (Start Broadcast)**.
6. Vuốt về màn hình chính và **mở game lên chơi**!
   - Cửa sổ PiP nổi lên trên game (có thể kéo góc/phóng to thu nhỏ, không làm tắt tiếng game).
   - **Vạch xanh lá** = lấy tức thì từ Cache (0 gọi API).
   - **Vạch xanh dương** = mới dịch từ Gemini và đã tự lưu vào Cache cho lần sau.

---

## Cách test nhanh trên iPhone NGAY LẬP TỨC (chưa cần chờ cài `.ipa`)
Nếu bạn muốn thử ngay trong 30 giây bằng chính bản Windows đang chạy:
- Phản chiếu màn hình iPhone lên Windows (bằng **3uTools**, **LetsView**, **LonelyScreen** hoặc **AirServer**), rồi chạy `python main.py` trên Windows → bấm **▶ Bắt đầu dịch màn hình** để dịch đè trực tiếp lên khung hình iPhone ngay trên màn hình PC!
