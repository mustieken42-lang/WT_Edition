# Karaca Hatır Plus 5in1 – Akıllı Kontrol Kartı

Kişisel proje: Arızalı Karaca Hatır Plus 5in1 makinesinin orijinal ana kartı
yerine, makinenin kendi ısıtıcılarını, sensörlerini ve ön panelini kullanan,
Wi-Fi/MQTT ile ev otomasyonuna bağlanan yeni bir kontrol kartı.

> ⚠️ **v0.1 İLK TASLAK – üretim için değildir.** Konnektörler, NTC değerleri,
> IR sensör pin sırası ve ön panel bağlantısı orijinal kart incelenince
> kesinleşecek. 230V devre içerir; izolasyon kuralları uygulanmadan kart
> basılmamalı.

## Dosyalar

| Dosya | Açıklama |
|---|---|
| `hardware/karaca_controller.kicad_pro` | KiCad proje dosyası (KiCad 7 ve üzeri ile açılır) |
| `hardware/karaca_controller.kicad_sch` | Şema (otomatik üretilir) |
| `hardware/karaca_controller_v0.1.pdf` | Şemanın PDF çıktısı (A1) |
| `hardware/karaca_controller.kicad_pcb` | PCB taslağı: yerleşim, netler, kart kenarı, izolasyon yarıkları (yollar henüz çizilmedi) |
| `hardware/karaca_controller.kicad_dru` | Özel tasarım kuralları (230V ↔ düşük gerilim ≥ 6 mm, L–N ≥ 2 mm) |
| `hardware/pcb_onizleme_v0.1.png` | PCB üstten görünüm önizlemesi |
| `hardware/tools/gen_pcb.py` | PCB'yi netlist'ten üreten betik (yerleşim + kurallar) |
| `hardware/tools/drc.py` | KiCad DRC'yi komut satırından çalıştırıp özetler |
| `hardware/tools/gen_schematic.py` | Şemayı üreten betik; **değişiklikler burada yapılır** |
| `hardware/tools/check_netlist.py` | Bağlantı denetimi (pin→net, boşta net, güç sürücüsü, 230V izolasyon) |
| `hardware/tools/sexp.py` | KiCad dosya okuyucu/yazıcı |

### Yeniden üretme ve denetleme

```bash
cd karaca-smart/hardware
python3 tools/gen_schematic.py
kicad-cli sch export netlist -o /tmp/k.net karaca_controller.kicad_sch
(cd tools && python3 check_netlist.py /tmp/k.net)
kicad-cli sch export pdf -o karaca_controller_v0.1.pdf karaca_controller.kicad_sch
(cd tools && python3 gen_pcb.py /tmp/k.net)
python3 tools/drc.py karaca_controller.kicad_pcb
```

> `gen_pcb.py` kartı **sıfırdan** üretir; KiCad'de elle yol çizmeye başladıktan sonra
> çalıştırmayın. O noktadan sonra şema değişiklikleri KiCad'de
> *Tools → Update PCB from Schematic (F8)* ile karta aktarılır.

Şemayı KiCad'de elle düzenlerseniz betiği tekrar çalıştırmayın; çalıştırırsanız
elle yapılan değişikliklerin üzerine yazılır. Elle düzenlemeye geçince betik
emekliye ayrılır.

## Blok yapısı

| # | Blok | Özet |
|---|---|---|
| 1 | 230V giriş + besleme | T10A sigorta, varistör, T1A ile ayrı beslenen HLK-10M05 (5V, lojik + ses) ve HLK-10M12 (12V, pompa) |
| 2 | Ana güvenlik rölesi + watchdog | Finder 40.31 (5V, 10A, bobin–kontak arası ~16 mm) röle tüm ısıtıcıların fazını taşır. Röle sadece `WDT_PULSE` kare dalga üretirken çeker (şarj pompası). Yazılım kilitlenirse ~0,3 s içinde enerji kesilir |
| 3 | Isıtıcı sürücüler | 2 × MOC3063 (sıfır geçişli opto-triyak) + BTA16-600BW: cezve 735 W, filtre U-rezistans 600 W. Burst-fire güç kontrolü |
| 4 | Sıfır geçiş | LTV-814 (AC girişli opto) |
| 5 | 3.3V regülatör | AMS1117-3.3. Pompa toprağı `GND_P`, lojik GND'ye tek noktadan (R11) bağlı |
| 6 | MCU | ESP32-S3-WROOM-1, RESET/BOOT tuşları, UART programlama konnektörü, durum LED'i |
| 7 | Sensörler | 2 × NTC girişi, IR köpük sensörü (modülasyonlu okuma), cezve var/yok girişi |
| 8 | Su sistemi | 12V damacana pompası (MOSFET), şamandıra ile **donanımsal** pompa kesme, 2 × temassız seviye sensörü, debimetre, HX711 terazi |
| 9 | Ön panel + ses | Ön panel konnektörü (I²C taslağı, TBD), I²S amfi modülü (MAX98357A) |

## ESP32-S3 pin atamaları

| GPIO | Sinyal | Yön | Not |
|---|---|---|---|
| IO1 | NTC_CEZVE | ADC1_CH0 | |
| IO2 | NTC_FILTRE | ADC1_CH1 | |
| IO4 | IR_RX | ADC1_CH3 | Köpük sensörü alıcısı |
| IO5 | IR_TX | Çıkış | IR LED sürücü (Q4) |
| IO6 | ZC_IN | Giriş (kesme) | Sıfır geçiş |
| IO7 | TRIAC_CEZVE | Çıkış | U1 opto |
| IO15 | TRIAC_FILTRE | Çıkış | U2 opto |
| IO16 | WDT_PULSE | Çıkış | Ana röle şarj pompası (yazılımla toggle, ≥1 kHz) |
| IO8 / IO9 | I2C_SDA / I2C_SCL | I²C | Ön panel (TBD) |
| IO10 | PANEL_INT | Giriş | Ön panel kesme |
| IO11 / IO12 | HX711_DT / HX711_SCK | | Terazi (demlik ağırlığı) |
| IO13 / IO14 | LEVEL_LOW / LEVEL_HIGH | Giriş | Hazne seviye sensörleri |
| IO17 | PUMP_EN | Çıkış | Pompa MOSFET (Q5) |
| IO18 | FLOW_IN | Giriş (sayıcı) | Debimetre |
| IO21 | CUP_DET | Giriş | Cezve var/yok |
| IO38 / IO39 / IO40 | I2S_BCLK / LRC / DIN | I²S | Sesli anons |
| IO41 | FLOAT_OK | Giriş | Şamandıra durumu (pompa beslemesi var mı) |
| IO42 | STATUS_LED | Çıkış | |
| TXD0 / RXD0 / EN / IO0 | Programlama | | J4 |

Boş bırakılanlar: IO3, IO45, IO46 (strapping), IO35–37 (octal PSRAM), IO19/20 (USB), IO47/48.

## PCB taslağı (v0.1)

![PCB önizleme](hardware/pcb_onizleme_v0.1.png)

- **Kart:** 200 × 125 mm, 2 katman, 3 × M3 montaj deliği. Ölçü **geçicidir**; makinenin içindeki yere göre küçültülecek.
- **Bölgeler:** solda 230V (giriş, sigortalar, varistör, triyaklar, ısıtıcı klemensleri), ortada izolasyon bariyeri (HLK modülleri, röle, optolar), sağda düşük gerilim (ESP32, regülatör, sensör ve pompa devreleri).
- **İzolasyon:**
  - Opto-triyakların ve sıfır geçiş optosunun altında frezeli yarık var.
  - Bariyer boyunca 6 mm genişliğinde yol/via yasak şerit var: hiçbir yol bariyeri geçemez.
  - Özel DRC kuralı: 230V bakır ile düşük gerilim bakırı arası ≥ 6 mm.
- **Net sınıfları:** `Mains` 2 mm yol, `Power` (12V/pompa/5V) 1 mm, diğerleri 0,3 mm.
- **ESP32 anteni** kartın üst kenarında; anten altında bakır yok.
- **GND dökümü:** Alt katmanda, sadece düşük gerilim bölgesinde.
- **DRC durumu:** Elektriksel kural hatası yok. Kalanlar: yolların henüz çizilmemiş olması (beklenen), yazı (silkscreen) çakışma uyarıları ve bu derleme ortamında footprint kütüphane tablosu olmaması uyarısı (sizin KiCad'inizde çıkmaz).
- **Yollar çizilmedi.** Seçenekler: KiCad'de elle çizim (230V kısmı için önerilen), ya da Freerouting eklentisiyle otomatik çizim. Otomatik çizimden sonra mutlaka DRC çalıştırın.

## Güvenlik katmanları (donanımda)

1. Isıtıcıların orijinal **termik sigorta + bimetal termostatı** kablo demetinde seri kalır.
2. **Ana röle + şarj pompalı watchdog**: firmware kilitlenirse ısıtıcıların enerjisi donanımsal olarak kesilir.
3. **Şamandıra** pompanın 12V beslemesini doğrudan keser.
4. 230V ve düşük gerilim arasındaki tek geçişler: HLK modülleri, röle, opto-triyaklar, LTV-814 (`check_netlist.py` bunu denetler).

## Açık konular (TBD)

- [ ] Orijinal ana kart ve ön panel fotoğrafları → ön panel arayüzü (J15)
- [ ] NTC'lerin 25 °C direnci → R15/R17 değeri
- [ ] IR köpük sensörünün pin sırası ve tipi → J7
- [ ] Cezve algılama tipi → J8
- [ ] Filtre rezistansı ölçümü (≈80–90 Ω beklenir) ve termik sigorta değeri
- [ ] Akım/güç ölçümü (BL0937) eklenmesi: yapışmış triyak/röle teşhisi
- [x] Footprint atamaları ve ilk PCB yerleşimi
- [ ] Kart ölçüleri ve vida delikleri (makinenin iç ölçüsüne göre)
- [ ] Yol çizimi (routing)
- [ ] Triyak soğutucu yeri ve ölçüsü
- Not: 735 W ≈ 3,2 A → BTA16'da ~4 W kayıp, soğutucu gerekir.
