FIELDS = [
    ("solicitud", "Fecha solicitud", "date"),
    ("fecha", "Fecha cotización", "date"),
    ("vendedor", "Vendedor", "text"),
    ("deteccion", "Detección de oportunidad", "text"),
    ("levantamiento", "Levantamiento en terreno", "text"),
    ("propuesta", "Elaboró propuesta técnica", "text"),
    ("fabrica", "Marca", "text"),
    ("area", "Área", "text"),
    ("rfq", "RFQ", "text"),
    ("cliente", "Cliente final", "text"),
    ("descripcion", "Descripción", "textarea"),
    ("clp", "Monto CLP", "number"),
    ("usd", "Monto USD", "number"),
    ("eur", "Monto EUR", "number"),
    ("margen", "% utilidad", "number"),
    ("utilidad_usd", "Utilidad US$", "number"),
    ("estado", "Estado", "select"),
]

STATUSES = [
    "Referencial",
    "Activa",
    "Perdida",
    "Ganada",
    "Anulada",
]

INITIAL_STATUSES = []

SELLER_COMMERCIAL_STATUSES = STATUSES

STATUS_TRANSITIONS = {
    status: [candidate for candidate in STATUSES if candidate != status]
    for status in STATUSES
}

REQUEST_STATUS_LABELS = {
    "borrador_solicitud": "Borrador",
    "registrada": "Registrada",
    "pendiente_asignacion": "Pendiente de asignación",
    "en_cotizacion": "En cotización",
    "requiere_informacion": "Requiere información",
    "entregada": "Entregada",
    "en_correccion": "En corrección",
}
