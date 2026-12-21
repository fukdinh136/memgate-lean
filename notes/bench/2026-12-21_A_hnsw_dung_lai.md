# Recall HNSW thay đổi theo lần dựng chỉ mục

Máy A, 21/12/2026, pgvector 0.8.7, `bench100k` (101.000 vector BGE), 200 truy vấn seed 0 như `scripts/hnsw_recall.py`.
Script: `scripts/hnsw_rebuild.py`. Lý do đo: máy B có recall dừng ở 0,989 khi `ef_search` từ 100 lên 200.

| Chỉ mục | ef 10 | ef 20 | ef 40 | ef 100 | ef 200 | Truy vấn trượt cả 10 ở ef 200 |
| --- | --- | --- | --- | --- | --- | --- |
| Có sẵn trên máy A | 0,9535 | 0,9600 | 0,9915 | 0,9925 | 0,9980 | 0 |
| Dựng lại, 64 MB, song song (99 s) | 0,9355 | 0,9475 | 0,9635 | 0,9745 | 0,9805 | 2 |
| Dựng lại, 512 MB, một tiến trình (187 s) | 0,9010 | 0,9390 | 0,9700 | 0,9910 | 0,9915 | 1 |
| Máy B (pgvector 1.0.0, để đối chiếu) | 0,9400 | 0,9625 | 0,9780 | 0,9890 | 0,9890 | có, số lượng không ghi |

- Cả 101.000 vector đều khác nhau, nên không phải do vector trùng như ghi chép của máy B đoán.
- Cùng dữ liệu, cùng truy vấn, recall ở ef 200 dao động 0,981 đến 0,998 theo chỉ mục; số của máy B nằm trong khoảng này.
- Mỗi kiểu chỉ dựng một lần, nên không kết luận kiểu dựng nào tốt hơn.

## Pool 40 ứng viên có làm máy A quét chính xác lại không

Script: `scripts/nearest_pool.py`, gọi thẳng `Store.nearest` với k = 20 (`retrieve` k = 5 lấy 4k ứng viên), chỉ đọc, một
kết nối, không có tải khác. Trong 35 giây chạy được 186 truy vấn: cả 186 lần đều đủ 20 mục, 0 lần quét chính xác lại; p50
của câu lấy ứng viên là 167 ms. Truy vấn là vector có sẵn trong kho, nên chưa phủ câu hỏi tự do. Kết luận: việc pgvector
0.8.7 chỉ trả 40 ứng viên không giải thích được vì sao `retrieve` trên máy A chậm hơn máy B khoảng 4 lần.
