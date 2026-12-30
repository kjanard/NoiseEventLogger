# TODO — แผนทดสอบตามมาตรฐาน IEC 61672 และประมาณการค่าใช้จ่าย (PTEC)

> บันทึกเมื่อ 2026-11-27 · อัปเดต 2026-12-30 · สถานะโปรเจกต์: **Phase 6 (Keep-Alive TLS Batch CSV Cloud Sync + Web Dashboard + Classifier v3.7 SSoT [Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain/Wind-Aware ±20m + Own-Pump + Rain-Aware + Night Quiet `21:00–05:59` Mode A]: Python ↔ Web JS 100.00% Bit-Exact Parity ผ่าน `tests/verify_v37_parity.py` ครบ 31 วัน `2026-11-28..12-30` / `40,248` แถว + ESP32-S3 Firmware v3.2 Causal Real-Time Streaming)** เสร็จสมบูรณ์และผ่านการทดสอบบนบอร์ดจริง (`3.42 MB / 7 วัน` ใน ~29 วิ, `0` เฟรมหลุด) + แท็ก `DOMESTIC_CLEANING_WINDOW` วันเสาร์ `08:30–13:00` + ฐานข้อมูล Ground Truth 18 วัน (Schema v3.1) แล้ว (พร้อมปรับขึ้นระดับ **L1** ทันทีเมื่อสอบเทียบกับ Calibrator จริง)
>
> **หมายเหตุความน่าเชื่อถือ:** รายการทดสอบด้านล่างสรุปจากความรู้ทั่วไปและผลค้นเว็บ ยังไม่ได้เทียบกับตัวมาตรฐาน IEC 61672 ฉบับจริง
> และ **ตัวเลขค่าใช้จ่ายไม่ใช่ราคาจริง** (PTEC ไม่ประกาศราคาสาธารณะ ต้องขอใบเสนอราคา) ให้ตรวจกับ PTEC และตัวมาตรฐานก่อนตัดสินใจ

---

## 0. เป้าหมายและระดับการอ้างอิง

| ระดับ | ความหมาย | ต้องมีอะไร |
| :--- | :--- | :--- |
| L0 (ตอนนี้) | Logger วัดสัมพัทธ์ `dBFS` ใช้แยกเสียงต่อเนื่องกับเสียงชั่วคราว | ไม่มี |
| L1 | วัดเป็น `dB SPL / dBA` ผ่านการสอบเทียบด้วย calibrator | calibrator IEC 60942 + A-weighting + Fast/Slow |
| L2 | ได้ใบสอบเทียบจากแล็บ ISO/IEC 17025 บอกความคลาดเคลื่อนเทียบเกณฑ์ Class 1/2 | ส่งแล็บทดสอบแบบ IEC 61672-3 |
| L3 | อ้างว่า "เป็น Class 1/2 ตาม IEC 61672" ได้ | ผ่าน pattern evaluation (IEC 61672-2) ซึ่งทำกับทั้งรุ่นโดยแล็บอิสระ |

**เป้าหมายที่แนะนำ: L2** อย่าเขียนว่า "Class 1/2" จนกว่าจะผ่าน L3 จริง
เขียนว่า "สอบเทียบกับ calibrator แล้ว ความไม่แน่นอน ±x dB" แทน

---

## 1. รายการทดสอบตาม IEC 61672

### 1.1 Periodic test (IEC 61672-3) — ส่วนที่ส่งแล็บสอบเทียบ
| # | หัวข้อทดสอบ | ตรวจอะไร | สถานะบอร์ด |
| :-: | :--- | :--- | :--- |
| 1 | ค่าที่อ่านได้ที่ความถี่ตรวจสอบ | อ่านที่ 94 dB / 1 kHz จาก calibrator ว่าตรงเกณฑ์ | รองรับแล้วใน NVS (`CAL 94.0` CLI) — รอ calibrator จริง |
| 2 | Self-generated noise | พื้นเสียงของเครื่องเมื่อติดไมค์ และแบบไฟฟ้า | วัดในกล่อง anechoic แล้ว (48 kHz / +33 dB: `bb_leq=-70.3`, `LAeq=-74.2`, `LA90=-74.2 dBFS`, ครบ 26 ย่าน; และ 32 kHz / +24 dB: `bb=-79.4 dBFS`) รอสอบเทียบเป็น `dBA` |
| 3 | Frequency weighting (อะคูสติก) | ตอบสนองความถี่ของ A/C/Z เทียบเกณฑ์ | มี IEC 61672-1 A-weighting แล้วที่ 48 kHz (≤ ±0.0054 dB); ขาด C/Z |
| 4 | Frequency weighting (ไฟฟ้า) | ป้อนสัญญาณไฟฟ้าตรงเข้าชุดประมวลผล | ต้องมีทางป้อนสัญญาณที่ทดสอบได้ |
| 5 | Time weighting ที่ 1 kHz | Fast (125 ms), Slow (1 s) และเทียบ A กับ C/Z | มี Fast/Slow (`LAeq`, `LA90`, `LAFmax`, `LASmax`) แล้ว; ยังไม่มีเทียบ C/Z |
| 6 | Level linearity | กวาดระดับทีละ 1–5 dB ว่าเป็นเส้นตรงในช่วงวัด | ยังไม่ได้ทดสอบ |
| 7 | Toneburst response | ตอบสนองต่อพัลส์สั้นของ F, S และ `Leq`/SEL | ยังไม่มี (มีตัวบูรณาการ Fast/Slow แล้ว รอทดสอบ toneburst) |
| 8 | Peak C sound level | ยอดเสียงสูงสุดแบบ C-weighted | ยังไม่มี (มี `bb_peak` แบบ unweighted) |
| 9 | Overload indication | แจ้งเตือนเมื่อสัญญาณเกินช่วง | รองรับแล้ว (`OVL`/`UR` บนจอ RLCD และใน JSON/CSV) |
| 10 | Stability | ค่าไม่ drift เมื่อรับเสียงดังนาน และในระยะยาว | รันต่อเนื่องภาคสนาม >20 ชม. เสถียรแล้ว เหลือทดสอบ drift เชิงปริมาณกับ calibrator |

### 1.2 Pattern evaluation (IEC 61672-2) — เฉพาะถ้าจะไป L3
- Directional response (ผลของทิศทางและตัวเครื่องต่อไมโครโฟน)
- Environmental: อุณหภูมิ ความชื้น ความดันบรรยากาศ
- EMC: ESD, RF immunity, สนามแม่เหล็กความถี่ไฟฟ้า, แหล่งจ่ายไฟ/แบตเตอรี่
- ไม่แนะนำสำหรับโปรเจกต์นี้ เพราะต้องทำกับทั้งรุ่นโดยแล็บอิสระ ใช้เวลานานและค่าใช้จ่ายสูง

### 1.3 มาตรฐานประกอบ
| มาตรฐาน | ใช้ทำอะไร |
| :--- | :--- |
| IEC 60942 | Calibrator ที่ใช้ตั้งค่าเครื่อง (94/114 dB ที่ 1 kHz) |
| IEC 61260-1 | ฟิลเตอร์ 1/3-octave (ตรงกับ 26 ย่านของเราที่ `63 Hz – 20 kHz`) |
| ISO 1996-1/-2 | วิธีวัดเสียงสิ่งแวดล้อม |
| ISO/IEC 17025 | มาตรฐานของแล็บสอบเทียบ |
| IEC 61252 | **ไม่ต้องใช้** ถ้าติดตั้งอยู่กับที่ ใช้เฉพาะถ้าทำ dosimeter ติดตัวคน |

---

## 2. งานฝั่งเฟิร์มแวร์ก่อนส่งทดสอบ (Phase 4 — ดำเนินการแล้ว)
- [x] ระบบสอบเทียบ: เก็บค่า `CALIBRATION_OFFSET_DB` และ per-band trim ถาวรใน NVS (`calibration.h/.cpp`) พร้อมคำสั่ง Serial CLI (`CAL 94.0`, `CAL OFFSET`, `CAL BAND`, `CAL STATUS`, `CAL RESET`) สำหรับ calibrator 94 dB
- [x] A-weighting ตามตาราง IEC 61672-1 แบบ time-domain 4-biquad DF2T IIR filter (`float32` hardware FPU) ที่ `48 kHz` (`dsp_octave.cpp`, error ≤ ±0.0054 dB ในช่วง `20 Hz – 20 kHz`)
- [x] Time weighting Fast (125 ms) / Slow (1 s) พร้อม integrating `LAeq`, `LA90`, `LAFmax`, `LASmax` (ส่วน C/Z peak เก็บไว้เป็นตัวเลือกในขั้นส่งสอบเทียบ PTEC)
- [x] Overload และ under-range indicator บนจอ ST7305 และใน JSON/CSV
- [x] ขยายความถี่เป็น 26 ย่าน (`63 Hz – 20 kHz`) ที่ `fs = 48 kHz` (`Nyquist = 24 kHz`, ลด clock drift ของ I2S จาก `+415 ppm` เหลือ `0 ppm` divider error)
- [x] เพิ่มตัวตรวจจับเสียงเตาฟู่อัตโนมัติแบบ **Dual-Path Twin-Peak (`v0.5.2` SSoT)**: ใช้รูปทรงยอดคู่ `2 kHz + 4 kHz` (หุบเว้า `2.5 kHz`, ลาดลง `5 kHz`) ผ่าน **Path A (`clean`) OR Path B (`water_masked`, `hf_ref_ex <= 7.0 dB`)** ความต่อเนื่อง `3` นาที + grace dip `1` นาที, แยกโมดูล [tools/acoustic_classifier.py](tools/acoustic_classifier.py) และรายงาน Dual-Output + Placement QA ใน [tools/analyze_noise_log.py](tools/analyze_noise_log.py)
- [x] ปรับ `SPEC.md` ให้ครอบคลุมสถาปัตยกรรม Phase 4–5 (`v0.5.2`), Dual-Path Detector, Schema CSV 75 คอลัมน์ และ JSON `"hf.mode"`

> **ข้อค้นพบสำคัญจากข้อมูลภาคสนามจริง 5 วัน (`2026-11-28` ที่ +24 dB, 1,207 นาที · `2026-11-29` ที่ +33 dB, 1,284 นาที · `2026-12-01` `v0.5.1`, 870 นาที · `2026-12-02` Negative Control เปิดน้ำล้น, 1,379 นาที · `2026-12-03` `v0.5.2` ถอดปลั๊กน้ำล้น, 1,346 นาที):**
> จากการบันทึกและยืนยัน Ground Truth หน้างานจริง พบว่าเสียง **เตาฟู่แรงดันสูงตัวจริง** มีทรงสเปกตรัม **Twin-Peak (`2 kHz + 4 kHz` โดยมีหุบเว้าที่ `2.5 kHz` และตกฮวบที่ `5 kHz`)** ทำให้ Path B (`water_masked`) กู้คืนรอบเที่ยงวันที่ `2026-12-01` (`11:29–14:29`) ที่ซ้อนกับเสียงน้ำพุได้ถึง **`147` นาที** (จากเดิม `10` นาที) และจับรอบเช้าได้ **`76` นาที** (`0` FP ช่วงบ่าย `15:40–17:25` และค่ำ `>= 18:00`) ขณะที่ชุดควบคุมเชิงลบวันที่ `2026-12-02` ซึ่งมีทั้ง **แอร์ Inverter ในห้องนอน** (`00:00–06:09`, PWM Carrier `16 kHz` ที่ `-72 dBFS` — ตัดช่วงในบ้านออกอัตโนมัติ) และ **อ่างน้ำล้นหน้าบ้านเปิดยาว `797` นาที** (`09:43–23:00`) ให้ **`0` False Positive ตลอดทั้งวัน** พร้อมตรวจพบ **Local HF/Water Masking (`808` นาที, `80.1%`, WARN)** และเมื่อถอดปลั๊กอ่างน้ำล้นในวันที่ `2026-12-03` (รันเฟิร์มแวร์ `v0.5.2` จริง ตรงกับ Python `1,346/1,346 = 100.00%`) ค่า Placement QA ลดลงเหลือ **`45` นาที (`4.9%`, `QA: OK`)** โดยไม่โดนแมลงกลางคืน `10 kHz` / `16 kHz` หลอก และได้บันทึกช่วงเตาฟู่หรี่เบา (`11:00–17:15`) ลง [tools/ground_truth.json](tools/ground_truth.json) เพื่อใช้ฝึกโมเดล ML ระยะถัดไป ในการส่งสอบเทียบ PTEC/NIMT **ต้องเน้นสอบเทียบ Acoustic Frequency Response ย่าน `2 kHz – 16 kHz` (โดยเฉพาะ `2k / 2.5k / 3.15k / 4k / 5k`) ควบคู่กับจุดอ้างอิง `1 kHz / 94 dB`** ด้วย

## 3. การทดสอบเอง (ใช้กล่อง anechoic ที่มีอยู่)
- [ ] วัด frequency response เทียบไมค์อ้างอิงแล้วทำตารางแก้ค่าต่อย่าน
- [ ] กวาดระดับที่ 1 kHz เพื่อดู linearity และจุด overload
- [ ] ทดสอบ directional response (หมุนบอร์ดทีละมุม)
- [ ] ทดสอบ drift ของ gain ตามอุณหภูมิ (`ES7210`)
- [ ] ทดสอบ EMC เบื้องต้น: เปิด Wi-Fi ขณะ `HTTP POST` ส่งข้อมูลแล้วดูพื้นเสียง (ตอนนี้เคยเปิด Wi-Fi ในกล่อง `bb` ยังนิ่งที่ ≈ -79.3 dBFS แต่ยังไม่ได้ทดสอบขณะ POST)
- [ ] จัดซื้อหรือยืม calibrator IEC 60942 Class 1/2

---

## 4. การส่งทดสอบกับ PTEC (ศูนย์ทดสอบผลิตภัณฑ์ไฟฟ้าและอิเล็กทรอนิกส์ สวทช.)

**ติดต่อ** (จากผลค้นเว็บ ควรยืนยันอีกครั้ง): 111 อุทยานวิทยาศาสตร์ประเทศไทย ต.คลองหนึ่ง อ.คลองหลวง จ.ปทุมธานี 12120
โทร 0 2117 8600 / 0 2564 6100 · อีเมล sales@ptec.or.th (หรือ sales.ptec@nstda.or.th) · ptec.or.th

**ต้องถามก่อนส่ง**
- [ ] PTEC มีขอบข่าย ISO/IEC 17025 สำหรับสอบเทียบเครื่องวัดเสียงตาม IEC 61672-3 หรือไม่ (ผลค้นไม่ยืนยัน ต้องถามตรงๆ)
- [ ] รับอุปกรณ์ที่ไม่ใช่รุ่นมาตรฐาน (บอร์ด dev ไม่มี Class จากผู้ผลิต) หรือไม่ ต้องใช้ทางป้อนสัญญาณไฟฟ้าแบบใด
- [ ] ออกใบรับรองแบบ "ผลการวัดเทียบเกณฑ์" ได้หรือไม่ (ไม่ใช่การรับรองว่าผ่าน Class)
- [ ] ทดสอบ EMC (ESD / RF immunity) ที่ PTEC ได้หรือไม่ ราคาต่อรายการ
- [ ] ระยะเวลาและเงื่อนไขการส่งเครื่อง

**เอกสารที่ควรเตรียม:** `SPEC.md`, รุ่น/Part ของไมค์ MEMS บนบอร์ด, ผลวัด anechoic (SPEC §5.5), ขั้นตอนเปิดโหมดทดสอบ, แหล่งจ่ายไฟและไฟล์ซอร์สเฟิร์มแวร์

### ประมาณการค่าใช้จ่าย (ใช้วางแผนเท่านั้น ไม่ใช่ราคาจริง)

| สถานการณ์ | รายการ | ประมาณการ (บาท) | ที่มาของตัวเลข |
| :--- | :--- | :--- | :--- |
| A | สอบเทียบแบบ IEC 61672-3 และรับรายงานผลเบี่ยงเบนจากเกณฑ์ | ประมาณ 3,000 – 20,000 | ผลค้นเว็บระบุราคาเครื่องวัดเสียงมาตรฐานอยู่ที่ "หลักพันถึงหลักหมื่น" บอร์ดเรามีขั้นตอนพิเศษ อาจสูงกว่า |
| B | A + characterization อะคูสติก/ทิศทาง + EMC เบื้องต้น | ประมาณ 50,000 – 300,000 | **สมมติฐานของผมเอง ยังไม่มีแหล่งยืนยัน** |
| C | Pattern evaluation (IEC 61672-2) ที่แล็บอิสระต่างประเทศ | อาจเกิน 500,000 และใช้เวลาเป็นปี | **สมมติฐานของผมเอง ยังไม่มีแหล่งยืนยัน** ไม่แนะนำ |
| เสริม | Calibrator IEC 60942 Class 1/2 | ขึ้นกับยี่ห้อ อาจหลักหมื่นบาทขึ้นไป | **ประมาณการ** ให้ขอราคาจริงจากผู้ขาย |

> ราคาจริงขึ้นกับ: Class ที่ขอ, จำนวนจุดความถี่/ระดับ, ต้องปรับแต่ง (adjustment) หรือไม่, และขอบข่ายของแล็บ

### ทางเลือกแล็บอื่น (จากผลค้นเว็บ ต้องตรวจสอบเอง)
- NIMT (สถาบันมาตรวิทยาแห่งชาติ): ห้องมาตรฐานอะคูสติกระดับชาติ
- Acoustic Laboratory Thailand (ALT) และแล็บเอกชน ISO/IEC 17025 อื่นๆ
- ขอใบเสนอราคาเปรียบเทียบอย่างน้อย 2–3 แห่ง

---

## 5. ลำดับงานที่แนะนำ
1. ถาม PTEC เรื่องขอบข่ายและเงื่อนไขรับอุปกรณ์ (ข้อ 4) ก่อนลงมือเขียนโค้ด
2. จัดหา calibrator และทำ L1 (SPL + A-weighting + Fast/Slow)
3. ทดสอบเองในกล่อง anechoic (ข้อ 3)
4. ส่งสอบเทียบเพื่อรับรายงาน (สถานการณ์ A) แล้วค่อยตัดสินใจว่าต้องการ B หรือไม่
5. ไม่ทำ L3 เว้นแต่มีความจำเป็นทางกฎหมายหรือการค้าที่ต้องอ้างว่าเป็น Class 1/2

## 6. งานพัฒนาต่อยอดในอนาคต (Future Backlog)
1. **[x] บันทึกอุณหภูมิและความชื้นจากเซ็นเซอร์ SHTC3 (`0x70`) บนบอร์ด (`Phase 5`, `v0.5.0–v0.5.1` — เสร็จแล้วและผ่านทดสอบภาคสนามจริง 14.5 ชม.):**
   - สร้างไดรเวอร์แบบ non-blocking บนบัสร่วม `TwoWire`/`s_i2cMutex` ([env_sensor.cpp](env_sensor.cpp)) อ่านทุก `10 s`, ตรวจ CRC-8, สั่ง `SLEEP` ทันทีหลังวัด, recovery ทุก `60 s`, ชดเชยความร้อนบนบอร์ดด้วย `CAL TEMP` + Magnus %RH (`-4.0 °C`), เพิ่มเสียงแจ้งเตือนเปิด/ปิดผ่าน `ES8311`, แก้ `ST7305` warm-reset (`10 MHz` + `SWRESET`), แยก Async HTTP/HTTPS worker และบันทึก `_p5.csv` `75` คอลัมน์ (`cal_db`, `temp_c`, `rh_pct`) พร้อมกราฟ/รายงานจุดน้ำค้าง
2. **[x] Dual-Path Twin-Peak Detector, Classification Core รองรับ ML, 8-Day Ground-Truth Manifest & Dual-Output Reports (`v0.5.2` + Hard-Negative Update):**
   - อัปเกรดตัวตรวจจับ `Path A (clean)` + `Path B (water_masked)` ตรงกันเป็น SSoT ทั้งใน `config.h`/`dsp_octave.cpp` และ [tools/acoustic_classifier.py](tools/acoustic_classifier.py) (ยืนยัน parity `100.00%` บนบอร์ดจริง `2026-12-03.csv`), เพิ่มระบบตัดช่วงในบ้านอัตโนมัติ, `Auto Quiet Baseline` ถ่วงน้ำหนักย่านเป้าหมาย, แจ้งเตือน Placement QA แบบ Broadband (`6.3 + 10 + 12.5 kHz`), รายงาน Dual-Output แบบ Gap-Aware (`No Data / Power Off` เมื่อ `dt > 5 min`), ขยาย [tools/ground_truth.json](tools/ground_truth.json) เป็น Schema v2.0 ครบ 8 วัน (`2026-11-28..12-06`), และเพิ่มกฎตัด `Hallway Inverter A/C` + แยกน้ำ 3 ชนิดในฝั่ง Python (ลด FP วันที่ `6 ธ.ค.` จาก `67m` เหลือ `0m`, คง `3 ธ.ค. EP-01 = 4m`; รอทบทวน `29 พ.ย.` / `1 ธ.ค.` ก่อนพิจารณาพอร์ตลงเฟิร์มแวร์)
3. **[x] Phase 6: Incremental HTTPS Batch CSV Cloud Sync & Self-Hosted Web Dashboard (`web/`, `tools/sync_logs.py`, `network_sync.cpp`):**
   - สร้างระบบอัปโหลดไฟล์ CSV จาก MicroSD ขึ้นเว็บแบบต่อท้ายเฉพาะบรรทัดใหม่ (`32 KB` PSRAM chunk ผ่าน Keep-Alive TLS แบบ zero-heap `FixedResponseStream` + 7-file Synced Cache + SNTP เฉพาะ 24 ชม. + `15 s` TLS timeout + `X-Byte-Offset` + `409` self-heal, `s_sd_mutex`, ปลุก Wi-Fi จาก `W:SLP` ทุก `30 นาที` ขณะชาร์จ / `1 ชม.` เมื่อใช้แบต หรือกด `KEY` ค้าง `1.5 วิ` / คำสั่ง `SYNC`), หน้าเว็บดู Spectrogram พร้อม **Classifier v3.7 SSoT** (`web/index.html`, `100.00%` parity กับ Python ครบ 31 วัน / `40,248` แถว ผ่าน `tests/verify_v37_parity.py`) + ระบบ **Revocable Read-Only Viewer Tokens & JSONL Audit Log** และสคริปต์ดึงไฟล์เข้า PC (`tools/sync_logs.py --analyze`) — ผ่านการทดสอบและคอมไพล์ตรวจสอบ `0 errors / 0 warnings` เรียบร้อย
4. **[ ] อุปกรณ์ป้องกันสภาพอากาศกลางแจ้งและจุดวางไมค์ (Acoustic Windscreen + Rain Hood + Placement):**
   - ใส่ฟองน้ำกันลม (`foam windscreen`) แบบเปิดเซลล์ทับไมโครโฟนพร้อมหลังคา/หมวกกันฝนขนาดเล็กที่ไม่บังช่องรับเสียง เพื่อกันลมปะทะความถี่ต่ำ (ลดการรบกวนย่าน `63–200 Hz`) และกันละอองฝนโดยไม่ลดทอนย่าน `2k–5k Hz` ของเสียงเตาฟู่
   - ปรับจุดติดตั้งไมโครโฟนให้ห่างจากแหล่งน้ำ/อ่างน้ำล้นใกล้ตัว (ยืนยันผลภาคสนามแล้ว: ปิดอ่างน้ำล้นลด `high_local_hf_masking` จาก `80.1%` เหลือ `4.9%` ช่วยคงความไวต่อเสียงเตาฟู่ระดับอ่อน)
5. **[ ] โมเดล ML จำแนกแหล่งเสียงแบบ Multi-Class (ต่อยอด `AcousticClassifier` ใน `tools/acoustic_classifier.py` + `tools/ground_truth.json`):**
   - ขยายชุดข้อมูล Ground Truth ใน [tools/ground_truth.json](tools/ground_truth.json) (`clean burner`, `water-masked burner`, `burner_medium_throttled`, `burner_low_simmer`, `hallway_inverter_ac`, `overflow_basin`, `hose_carport_wash`, `brief_rain`, `crickets`, `ultrasonic`, `vehicle`) จากหลายวัน/หลายสภาพอากาศ แล้วฝึกโมเดลน้ำหนักเบา (เช่น LightGBM / Random Forest / TinyML on-device) เสียบเข้าแทนที่ `RuleBasedTwinPeakClassifier` ผ่านคลาสฐาน `AcousticClassifier` โดยไม่ต้องแก้โค้ดสร้างกราฟ/รายงาน

