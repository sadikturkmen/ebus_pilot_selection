# İstanbul E-Bus Pilot Selector

İstanbul'da ilk elektrikli otobüs pilot hattını seçmek için hazırlanmış tekrar çalıştırılabilir bir karar destek projesi. Ana karar hikayesi:

**"İstanbul'da ilk e-bus pilot hattı neden MR42 olmalı?"**

Proje, aday İETT hatları için talep yoğunluğu, hat mesafesi, güzergah eğimi ve durak kapsamını tek bir pilot skorunda birleştirir. Çıktılar Kaggle notebook, GitHub reposu ve sunumda kullanılabilecek CSV, PNG, HTML ve PDF dosyalarıdır.

## Hızlı Başlangıç

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Canlı/minik İETT verisini indir:

```bash
PYTHONPATH=src python -m ebus_pilot fetch \
  --config config/candidate_lines.yaml \
  --out data/interim
```

Hazır yoğunluk CSV'si bir CKAN/resource URL olarak verilecekse:

```bash
PYTHONPATH=src python -m ebus_pilot fetch \
  --config config/candidate_lines.yaml \
  --density-url "https://example.com/bus_line_density.csv" \
  --out data/interim
```

Eğim ve pilot skor analizini çalıştır:

```bash
PYTHONPATH=src python -m ebus_pilot analyze \
  --data data/interim \
  --out outputs
```

Dashboard ve strateji slaytını üret:

```bash
PYTHONPATH=src python -m ebus_pilot report \
  --scores outputs/pilot_selection_scores.csv \
  --out outputs/dashboard
```

API kotası veya internet sorunu yaşamadan demo çalıştırmak için:

```bash
PYTHONPATH=src python -m ebus_pilot demo --fixture
```

Alternatif olarak demo adımlarını tek tek çalıştırmak için:

```bash
PYTHONPATH=src python -m ebus_pilot analyze \
  --data tests/fixtures/mini_gtfs \
  --out outputs/demo \
  --mock-elevation

PYTHONPATH=src python -m ebus_pilot report \
  --scores outputs/demo/pilot_selection_scores.csv \
  --out outputs/demo/dashboard \
  --score-output outputs/demo/pilot_selection_scores.csv
```

## Proje Yapısı

```text
config/
  candidate_lines.yaml
  scoring_weights.yaml
notebooks/
  01_istanbul_ebus_pilot_selection.ipynb
src/ebus_pilot/
  cli.py
  data_sources.py
  elevation.py
  gtfs_builder.py
  scoring.py
  slope.py
  visualization.py
tests/
  fixtures/mini_gtfs/
```

## Veri Kaynakları

- İBB Açık Veri / İETT GTFS: https://data.ibb.gov.tr/en/dataset/iett-gtfs-verisi
- B40 mirror: https://opendata.b40cities.org/dataset/iett-gtfs-data/resource/cdc3f69e-a6cb-4017-a8b5-f9b849806a58
- İETT hat-durak SOAP servisleri: kod içindeki `IettClient`
- OpenTopoData API: https://www.opentopodata.org/api/

Büyük ham dosyalar GitHub'a alınmaz. `hourly_transportation_*.csv`, elevation cache ve büyük çıktı klasörleri `.gitignore` içindedir. Küçük fixture veri test ve Kaggle fallback için repoda tutulur.

## Aday Hatlar

Varsayılan adaylar `config/candidate_lines.yaml` içindedir:

`MR42, MR60, 73F, DS1, DS2, 16YK, 19D, 29M1, 29M2, 9A, KM2, 54HA, UM36, AND1A, 89BS, 58S`

## Metodoloji

1. Seçili hatlar için İETT servislerinden durak sırası alınır.
2. Durak koordinatlarından GTFS benzeri `routes`, `trips`, `stops`, `shapes` tabloları üretilir.
3. Shape noktaları 100 metre aralıkla örneklenir.
4. Her örnek noktaya OpenTopoData ile yükseklik eklenir. API cevapları `cache/elevation_cache.json` içinde saklanır.
5. Ardışık noktalar arasında haversine mesafesi hesaplanır.
6. Segment eğimi hesaplanır:

```text
grade_percent = elevation_difference / distance_m * 100
```

7. Hat bazında mesafe, tırmanış, iniş, maksimum eğim, ortalama pozitif eğim ve yüksek eğimli segment uzunlukları özetlenir.
8. Talep, mesafe, eğim ve durak kapsamı ile pilot skoru üretilir.

## Skor Ağırlıkları

`config/scoring_weights.yaml`:

```text
Yolcu yoğunluğu  %40  yüksek daha iyi
Kısa mesafe      %30  düşük daha iyi
Düşük eğim       %20  düşük daha iyi
Durak kapsamı    %10  50 durakta skor tavanı
```

Eksik veri politikası:

- Rota/durak verisi yoksa hat skor dışı kalır.
- Yolcu yoğunluğu yoksa eğim ve mesafe raporlanır, ancak pilot skoru verilmez.
- Hatalı veya eksik elevation segmentleri atlanır ve loglanır.

## Üretilen Çıktılar

```text
outputs/pilot_selection_scores.csv
outputs/line_metrics.csv
outputs/route_slope_summary.csv
outputs/route_slope_segments.csv
outputs/route_slope_analysis.log
outputs/profiles/*.png
outputs/dashboard/pilot_selection_dashboard.png
outputs/dashboard/ebus_pilot_strategy_slide.html
outputs/dashboard/ebus_pilot_strategy_slide.png
outputs/dashboard/ebus_pilot_strategy_slide.pdf
```

PNG/PDF slayt üretimi için sistemde Chromium veya Chrome varsa HTML otomatik render edilir. Yoksa HTML ve matplotlib dashboard çıktıları yine üretilir.

## Kaggle Notebook

Notebook:

```text
notebooks/01_istanbul_ebus_pilot_selection.ipynb
```

Akış:

- Problem tanımı ve varsayımlar.
- Canlı veri indirme denemesi.
- İnternet veya servis erişimi yoksa `tests/fixtures/mini_gtfs` fallback'i.
- Pipeline çalıştırma.
- Skor tablosu ve MR42 karar grafikleri.
- Faz 2 stratejisi: kısa/orta mesafede e-bus, uzun mesafede hidrojen yakıt hücreli otobüsler.

## Test

```bash
python -m unittest discover -s tests
```

Test kapsamı:

- Haversine mesafesi.
- 100 m shape örnekleme.
- Eğim metrikleri.
- Skor normalizasyonu ve ağırlıklı pilot skoru.
- Mini fixture ile `analyze -> report` entegrasyon akışı.

## Sınırlılıklar

- Bu sürümde shape, seçili hatların durak koordinatları üzerinden türetilir. Gerçek yol geometrisini birebir temsil etmeyebilir.
- Eğim analizi 100 m örnekleme ve kullanılan elevation dataset'inin çözünürlüğüne bağlıdır.
- Yolcu yoğunluğu, eldeki aylık/hat bazlı toplu taşıma verisiyle sınırlıdır.
- Pilot kararı operasyonel saha kısıtları, araç/şarj altyapısı, garaj konumu ve filo planıyla birlikte doğrulanmalıdır.

## English Summary

This project turns an Istanbul public-transport analysis into a reproducible e-bus pilot route selector. It fetches small line-stop datasets, builds GTFS-like tables, adds elevation data through OpenTopoData, computes slope metrics, scores candidate bus lines, and generates static dashboard assets.

The default decision story is: **MR42 is the strongest first e-bus pilot candidate** because it combines strong passenger demand, manageable route length, acceptable slope, and sufficient stop coverage. Phase 2 extends battery-electric buses to similar short/medium routes while reserving future hydrogen fuel-cell buses for longer and higher-range corridors.

Run:

```bash
PYTHONPATH=src python -m ebus_pilot fetch --config config/candidate_lines.yaml --out data/interim
PYTHONPATH=src python -m ebus_pilot analyze --data data/interim --out outputs
PYTHONPATH=src python -m ebus_pilot report --scores outputs/pilot_selection_scores.csv --out outputs/dashboard
```

License: MIT.
