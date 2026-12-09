# Contrato adicional de NODE/01

Los endpoints históricos siguen usando la identidad de sesión y los procedimientos existentes. Las modalidades requieren `IOT43_ENABLED=true` e `IOT_CONTINUOUS_MODALITIES=true`. El broker es compartido por los hilos de un solo proceso de FastAPI.

| Operación | Resultado |
| --- | --- |
| GET `/plataforma/status` | Añade `modalidades=true` cuando la función está habilitada. |
| POST `/plataforma/modos/exhibicion/{id_unidad}` | El titular abre o cierra una exhibición del vehículo 1 mediante `habilitada`. La vigencia se limita a la configuración de reservas existente. |
| POST `/plataforma/reservas` | Reutiliza el ID de la unidad física si tiene una exhibición vigente. Permite una reserva y deja el mando del propietario en espera. |
| POST `/plataforma/modos/{id_vehiculo}/fuente` | Recibe `fuente` y `confirmado: true`. Con los enlaces listos devuelve permiso, barrera y espera de neutral. |
| POST `/plataforma/modos/{id_vehiculo}/fuente/renovar` | Renueva una fuente vigente usando `X-IoT-Source`. Una renovación jamás adquiere una fuente nueva. |
| DELETE `/plataforma/modos/{id_vehiculo}/fuente` | Desarma solamente el permiso incluido en `X-IoT-Source`. |
| POST `/plataforma/modos/voz/texto` | Devuelve una interpretación local sin cuota. |
| POST `/plataforma/modos/voz/audio?proveedor=groq` | Acepta audio acotado de un comprador. FastAPI conserva la clave del proveedor y comprueba el resultado. |
| POST `/plataforma/modos/voz/{id_vehiculo}/propuestas` y `/confirmar` | Exigen la fuente VOICE y la autorización vigente del comprador. La propuesta dura 15 s y queda ligada a la barrera de STOP. |

Las escrituras físicas de MANUAL, VISION y MOTION usan `X-IoT-Source` y la barrera vigente. Los pulsos se resuelven con el ID autorizado del catálogo. Las direcciones sostenidas validan el nombre y código actual del vehículo. Los pulsos individuales conservan el historial con origen de modalidad y las transiciones sostenidas pueden persistirse por configuración. Las renovaciones quedan fuera del historial. DETENER mantiene la autorización por unidad y actúa aun cuando no haya fuente vigente.

## Protocolos del ESP8266

- **Normal de ocho campos.** El dispositivo identifica cada latido mediante reto y devuelve acuses correlacionados. Al activar `IOT_CONTINUOUS_SIMULATION_ONLY=true` sólo se admite actuación simulada y se exige un acuse neutral con `simulado=true` antes de declarar disponible el canal.
- **Evaluación supervisada de nueve campos.** `IOT_CONTINUOUS_EVALUATION_PROTOCOL=true` admite el latido que incluye `evaluacion` y responde con `supervisada=true`. El firmware autoriza pulsos tras `ARMAR EVALUACION` y publica `lista` cuando tiene neutral fresco. El servidor limita este perfil a pulsos manuales, bloquea Q5 y diagonales, y cierra el enlace al desarmar. La pérdida de la reserva obliga a abrir una nueva. Este perfil informa la disposición y el estado del enlace. La confirmación de la salida se toma del monitor serie cuando se haga la prueba física.

La configuración local de Windows deja la evaluación física inhibida. Las pruebas automáticas usan un dispositivo simulado para verificar ambos formatos. El nivel eléctrico y la actuación mecánica quedan pendientes.
