# Báo cáo Thực nghiệm: DDR Downstream GKT - Seed 1234 (Part 2)

## 1. Mục đích Thực nghiệm
Thực nghiệm này nhằm đánh giá độ bền vững (robustness) và hiệu năng của kiến trúc mạng Graph Knowledge Tracing (GKT) khi đối mặt với các nhiễu loạn về cấu trúc đồ thị tri thức (Graph Perturbations), được định lượng thông qua chỉ số Data Disruption Rate (DDR).

## 2. Thông số Dữ liệu và Mô hình
* **Dataset**: `XES3G5M` (Lưu ý: Tập dữ liệu này đã được tinh chỉnh, không bao gồm dữ liệu từ tập ASSIST2012 theo đúng quy tắc thực nghiệm).
* **Số lượng tương tác (Interactions)**: ~6.41 triệu lượt tương tác huấn luyện.
* **Số lượng khái niệm (Concepts/Nodes)**: 850 - 858 nodes (tùy thuộc vào từng Fold).
* **Kiến trúc mạng (Model)**: `gkt` (Graph Knowledge Tracing).
* **Cấu hình Backbone**: Tuân thủ tuyệt đối cấu trúc file `configs/xes3g5m.yaml` (không thay đổi backbone, giữ nguyên thiết lập `max_degree` của paper gốc).

## 3. Các Tham số Huấn luyện (Training Parameters)
* **Số vòng lặp (Epochs)**: 10 Epochs / cấu hình.
* **Experiment Seed**: `1234`
* **Perturb Seed**: `1234`
* **Tỉ lệ chia dữ liệu (Train/Valid/Test)**: `0.7 : 0.1 : 0.2`
* **Cross-validation Folds**: 
  * Fold 0 (Split Seed: `1234`)
  * Fold 1 (Split Seed: `1235`)
  * Fold 2 (Split Seed: `1236`)
* **Chỉ số đánh giá**: AUC (Area Under Curve) và Accuracy.

## 4. Các Toán tử Nhiễu loạn Đồ thị (Graph Operators)
Thực nghiệm Part 2 áp dụng các phương pháp làm nhiễu cấu trúc đồ thị sau:

### 4.1. Cấu hình tiêu chuẩn (ps = 0.1, 0.2, 0.3)
1. **`node_drop`**: Xóa ngẫu nhiên các đỉnh (và các cạnh liên kết) trong đồ thị tri thức với xác suất $p \in \{0.1, 0.2, 0.3\}$. Mức độ đứt gãy DDR dao động từ ~20% đến ~56%.
2. **`prereq_preserve`**: Gây nhiễu cấu trúc nhưng cố gắng bảo tồn các cạnh mang ý nghĩa "điều kiện tiên quyết" (prerequisite) với xác suất $p \in \{0.1, 0.2, 0.3\}$. Phương pháp này tạo ra DDR thấp hơn (từ ~8% đến ~24%), bảo toàn được tính logic của đồ thị.

### 4.2. Cấu hình Anchor (Mốc đối chuẩn cực đại)
* **`node_drop p=0.9`**: Xóa tới 90% số đỉnh trong đồ thị. Đồ thị từ hơn 1100 cạnh bị thu hẹp chỉ còn khoảng 11-13 cạnh (DDR lên tới ~99%). Đây là mốc anchor để đánh giá xem GKT sẽ hoạt động ra sao khi đồ thị gần như trống rỗng (cấu trúc đồ thị bị phá hủy hoàn toàn).

## 5. Phương thức Triển khai & Đồng bộ
Khối lượng tính toán khổng lồ được chia tải song song trên 2 hệ thống:
* **Máy trạm (Server A)**: Xử lý toàn bộ **Fold 0** và **Fold 1**. (Đồng thời hỗ trợ chạy thêm cấu hình `node_drop p=0.9` cho Fold 2).
* **Máy chủ (Server B)**: Xử lý các cấu hình của **Fold 2**.
* **Đồng bộ hóa**: Kết quả từ cả hai máy được lưu trực tiếp vào file chia sẻ `results/q1/ddr_downstream_gkt/ddr_downstream_gkt_seed1234_part2.csv` và được đồng bộ liên tục thông qua Git (`git pull --rebase` -> Giải quyết Conflict -> `git push`).

## 6. Đính chính Cấu hình Lịch sử (Provenance Recovery)
Thông qua quá trình rà soát lịch sử (audit), các thông số siêu tham số (hyperparameters) chính xác được ghi nhận như sau (thay thế cho những ghi nhận không chính xác trước đây):
* **GKT (Graph Knowledge Tracing)**: Chạy với **Epochs = 10** và **Batch Size = 4** (dựa trên bằng chứng mạnh nhất tại commit `619c02cf`). Lưu ý: file cấu hình hiện tại `configs/xes3g5m.yaml` đang lưu mức `batch_size: 8` là một thiết lập được cập nhật sau này (từ ngày 24/06/2026) và không phản ánh tham số đã chạy để tạo ra kết quả AUC gốc.
* **simpleKT (Sequence Model Baseline)**: Chạy với **Epochs = 30** và **Batch Size = 64** (dành cho Phase 3/Baseline). Bất kỳ văn bản nào trước đây nhắc đến việc simpleKT chạy 10 epochs đều là không chính xác và đã được đính chính.
