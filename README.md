# Game Screen Translator — Prototype (Windows) → Lộ trình port iOS (ReplayKit + PiP)

Ứng dụng dịch màn hình game theo thời gian thực sử dụng **Google AI Studio (Gemini API)** kết hợp **OCR nội bộ + Smart Cache 4 tầng** để:
- **Lần đầu mở menu / hộp thoại**: Tự động nhận diện chữ, gom toàn bộ chữ mới gửi 1 lần duy nhất lên Gemini API, vẽ đè bản dịch ngay lên màn hình và **lưu vĩnh viễn vào SQLite**.
- **Các lần sau mở lại menu đó**: Hiện lại bản dịch **tức thì (< 5ms)**, **0 lần gọi API**, không tốn token.
- **Tự động nhận diện số động (Template Cache)**: VD lần đầu dịch `"Attack +150 (Lv.12)" -> "Tấn công +150 (Cấp 12)"`, lần sau lên `"Attack +980 (Lv.45)"` tự điền `"Tấn công +980 (Cấp 45)"` mà **không cần gọi API lại**.
- **Đa ngôn ngữ**: Mặc định **Tiếng Anh → Tiếng Việt**, hỗ trợ chọn tự do nhiều ngôn ngữ nguồn/đích (Trung, Nhật, Hàn, Thái, Nga, Pháp, Đức, Tự động nhận diện...).

---

## Cách chạy trên Windows

1. Cài thư viện (nếu chưa có):
   ```powershell
   pip install -r requirements.txt
   ```
2. Khởi chạy ứng dụng:
   ```powershell
   python main.py
   ```
3. Lấy API Key miễn phí tại [Google AI Studio](https://aistudio.google.com/apikey), dán vào ô **API Key** và bấm **Kiểm tra Key**.
4. Bấm **🎯 Chọn vùng màn hình game** rồi kéo khung bao quanh cửa sổ game (hoặc cửa sổ phản chiếu iPhone).
5. Chọn chế độ hiển thị:
   - **Đè trực tiếp lên chữ trong game (Click-through)**: Vẽ đè đúng vị trí chữ gốc, xuyên chuột để vẫn thao tác game bình thường, và tự động ẩn khỏi ảnh chụp (`WDA_EXCLUDEFROMCAPTURE`) để không bị OCR đọc ngược lại chữ tiếng Việt.
   - **Cửa sổ nổi PiP (Mô phỏng iOS)**: Xem trước đúng trải nghiệm cửa sổ nổi Picture-in-Picture sẽ có trên iPhone.
6. Bấm **▶ Bắt đầu dịch màn hình**!

---

## Kiến trúc tương thích 1-1 khi port sang iOS Native (Swift)

| Module Python (Prototype) | Module Swift tương ứng trên iOS |
|---|---|
| `core/capture.py` (`mss` + `dHash`) | `ReplayKit` (`RPBroadcastSampleHandler`) + `vImage` dHash |
| `core/ocr.py` (`RapidOCR`) | Apple `Vision` (`VNRecognizeTextRequest` — chạy offline trên Neural Engine) |
| `core/cache.py` (SQLite 4 tầng + JSON export) | SQLite / SwiftData cùng schema (nhập trực tiếp file `.json` đã xuất từ bản Windows!) |
| `core/translator.py` (`google-genai` JSON batch) | `URLSession` gọi trực tiếp Gemini REST API cùng prompt & JSON schema |
| `ui/overlay_window.py` (`PiPSimulatorWindow`) | `AVPictureInPictureController` + `AVSampleBufferDisplayLayer` |
