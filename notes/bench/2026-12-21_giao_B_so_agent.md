# Giao máy B: đo theo số agent, lặp lại 3 lần

Giao ngày 21/12/2026. Không sửa code sản phẩm, không gọi LLM, không tốn API.

## Cần gì

| Trục | Các mức | Lặp |
| --- | --- | --- |
| Số agent, trên 100.000 mục | 1, 5, 10, 20 | 3 |
| Số mục, với 10 agent | 10.000 (mức 100.000 dùng chung với hàng trên) | 3 |

Tổng cộng 15 lần đo. Mỗi thao tác luôn có 1.000 mẫu: 1 agent chạy 1.000 vòng, 20 agent chạy 50 vòng.

## Chạy

Cắm sạc, tắt ứng dụng nặng, tạm dừng các container khác trong lúc đo.

```bash
git fetch && git switch bench-b-viec-bc && git merge origin/bench-a
export PG=postgresql://memgate:memgate@127.0.0.1:5432/memgate
docker exec infra-postgres-1 psql -U memgate -d memgate -At -c \
  "SELECT 'bench10k', count(*) FROM bench10k.items UNION ALL SELECT 'bench100k', count(*) FROM bench100k.items"

# thử nhanh một lần, ghi vào thư mục riêng
REPS=1 AGENTS=5 TOTAL=50 OUT=/tmp/thu scripts/run_agents.sh

caffeinate -i scripts/run_agents.sh
.venv/bin/python scripts/summarize_agents.py
```

Bước kiểm schema phải ra ít nhất 10.000 và 100.000 mục. Lần đo trên 100.000 mục trước đây mất khoảng 111 s để chép dữ
liệu cộng 41 s để đo với 10 agent; các mức khác chưa đo bao giờ nên không đoán trước được. Dừng giữa chừng thì chạy lại
cùng lệnh, script bỏ qua lần đã xong.

## Kiểm trước khi gửi

- Đủ 15 file `results/bigdata/ag*-r*.json`, không còn file `.tmp`, script kết thúc với mã 0.
- Không file log nào có dòng `Lỗi:` hay `KHÔNG dùng` (chỉ mục HNSW).
- Bảng `results/bigdata/agents.md` có 5 hàng, cột "Lần" đều là 3, cột "Mẫu mỗi lần" đều là 1.000.
- Lần nào lệch hẳn hai lần kia thì ghi lại, không xoá và không tự đo lại cho đẹp số.

```bash
git add -f results/bigdata/ag* results/bigdata/agents.md
git commit -m "Bench B: do theo so agent 1/5/10/20 va lap 3 lan"
git push origin bench-b-viec-bc
```

## Khi có số, máy A sẽ

- Vẽ hai đồ thị cho VI-G: p95 theo số agent, p95 theo số mục.
- Thay số ở bảng độ trễ và slide 17 bằng trung bình 3 lần, kèm khoảng dao động; bỏ câu "chỉ đo một lần" ở Hạn chế.
