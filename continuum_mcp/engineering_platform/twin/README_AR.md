# Digital Twin — منظومة التوأم الرقمي

حزمة داخل `continuum_mcp/engineering_platform/twin/`: مخزن سلاسل زمنية دائم، موصلات بروتوكولات حقيقية (MQTT · OPC UA · Modbus TCP)، ربط القياسات بعناصر الموديل، ومحرك تنبيهات.

## 1. المخزن — `store.py`

SQLite (WAL) بجداول: `series` (تعريف السلسلة: metric، unit، source، data_origin، element_id)، `samples` (مفتاح أساسي `series_id + ts_ms`)، `alert_state`، `alert_events`.

* كل نقطة: وقت (UTC)، قيمة، جودة (`good`/`uncertain`/`bad`)، ووقت الاستلام.
* الكتابة دُفعية داخل معاملة واحدة؛ إعادة إرسال نفس النقطة لا تُكررها. نفس الوقت بقيمة مختلفة = **تعارض** (`SampleConflictError`) أو `ignore` أو `replace` باختيار صريح.
* استعلام بنطاق زمني، أحدث نقطة، إحصاءات، تجميع بنوافذ (`count/avg/min/max/sum/first/last` + عدّ الجودات)، كشف فجوات (بداية/داخل/نهاية)، تقليم (`prune`).

لا استيفاء ولا تعبئة: النقطة الغائبة تبقى غائبة وتُبلَّغ كفجوة.

## 2. الموصلات — `connectors/`

| الموصل | البروتوكول | التحقق |
|---|---|---|
| `MqttClient` / `MqttTelemetryConnector` | MQTT 3.1.1 على TCP: CONNECT/CONNACK، SUBSCRIBE/SUBACK، PUBLISH QoS 0/1 مع PUBACK، PINGREQ/PINGRESP، DISCONNECT | اختبار حقيقي ضد broker مستقل (amqtt) في نفس البيئة: نشر، استقبال، وأمر كتابة مع تأكيد |
| `OpcUaClient` / `OpcUaTelemetryConnector` | OPC UA Binary / UA-TCP: HEL/ACK، OpenSecureChannel، CreateSession، ActivateSession، Read، Write، CloseSession. SecurityPolicy **None** ومستخدم مجهول | جلسة حقيقية ضد سيرفر مستقل (asyncua): قراءة متغيرات، كتابة، قراءة تحقق، ومعالجة NodeId غير موجود |
| `ModbusTcpClient` / `ModbusTelemetryConnector` | Modbus TCP: FC 1،2،3،4،5،6،15،16 + استثناءات، تحويل uint16/int16/uint32/int32/float32، ترتيب الكلمات | قراءة وكتابة حقيقية ضد سيرفر مستقل (pymodbus)، والكتابة تُتحقق بإعادة القراءة |
| `SimulatedPlantConnector` | محاكي داخلي | **مُعلَّم صراحة** كبيانات محاكاة في كل قراءة وتقرير وسلسلة (`data_origin="simulator"`، رسالة `SIMULATED DATA`) |

التحقق من الكتابة صريح في كل موصل:

* MQTT: `broker-ack` (PUBACK فقط) أو `device-echo` عند تكوين موضوع صدى يرد بالقيمة.
* OPC UA: قراءة تحقق بعد الكتابة (`read-back`).
* Modbus: قراءة تحقق بعد الكتابة (`read-back`).
* المحاكي: `simulator-internal` مع تحذير.

## 3. الربط والتنبيهات — `binding.py` · `alerts.py`

* `AssetBinder` يربط سلسلة بعنصر BIM، يرفض عنصرًا غير موجود، ويكشف: سلاسل غير مربوطة، عناصر غير معروفة، تكرار نفس القياس لعنصر.
* قواعد التنبيه: عتبة (`above`/`below`/`outside`) مع hysteresis وزمن ثبات (`for_seconds`)، معدل التغير لكل دقيقة، انقطاع البيانات (staleness)، وجودة غير مقبولة. الحالة (`ok`/`pending`/`firing`) تُحفظ، والحدث يُكتب عند التغيّر فقط.

## 4. خط السحب — `ingest.py`

`TelemetryPipeline(store, connector, specs, alert_engine=...)`: يقرأ من الموصل، يسجّل السلسلة تلقائيًا (أو من `SeriesSpec` مع ربط العنصر)، يتحقق من تطابق الوحدة، يكتب دفعة، ثم يقيّم التنبيهات. أي خطأ موصل أو مخزن يُسجَّل في التقرير ولا يوقف الحلقة.

## 5. اختيار الموصل — `select.py`

`select_connector(protocol=..., host=..., port=..., points=[...], simulator_points=[...])` يفحص المنفذ أولاً: إذا استجاب يعيد الموصل الحقيقي، وإذا لم يستجب يعيد المحاكي مع سبب واضح وتحذير `SIMULATED`. لا يوجد مسار يقدّم بيانات محاكاة على أنها حيّة.

## 6. الحدود — Limits (صريحة)

* OPC UA: سياسة أمان `None` فقط (بدون شهادة/تشفير)، ولا اشتراكات (subscriptions)، ولا تاريخ، ولا استدعاء دوال، ولا تصفح.
* MQTT: QoS 0/1 فقط، بدون TLS/شهادة عميل، وبدون Topics خاصة بالـ broker (`$...`).
* Modbus: TCP فقط (لا RTU تسلسلي)، وحدود عدد السجلات حسب البروتوكول.
* المخزن: بلا ضغط، وبلا سياسة احتفاظ تلقائية (متاح `prune` صريح).
* التنبيهات: تقييم بالاستدعاء (polling) لا اشتراك حدثي.
* المحاكي ليس بديلاً عن جهاز: أي رقم منه يُعرَض كبيانات محاكاة.
