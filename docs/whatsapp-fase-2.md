# Fase 2 · Simulador de consultas

En Administración → Simulador de WhatsApp, el superadministrador trabaja con Ana y Leo, perfiles ficticios. Buscar ITS-SOL-000458 con Ana y repetir con Leo. Solo Ana recibe el estado aunque ambos atienden a Banco Sur. No se crean usuarios ni solicitudes.

En Mi WhatsApp, un vendedor activo con número verificado y permiso de lectura puede consultar sus propias solicitudes. El servidor resuelve su identidad en cada consulta. No existe selector de vendedores reales. La entrega del código por Meta sigue pendiente.

El simulador reconoce patrones de texto. Probar «Mis pendientes», «Esta semana» (desde el lunes en la zona horaria configurada), «Cliente Banco Sur», «En cotización», «Cotizaciones listas» (entregadas o emitidas) y folios ITS-SOL o ITS-COT. Cada envío reemplaza la consulta anterior. No se guarda el contenido del chat. Se presentan hasta cinco resultados por página ordenados por última edición en el portal.

Se excluyen borradores, históricos ITS-LEG y registros sin coincidencia de owner_id. La coincidencia por nombre no autoriza acceso. La respuesta para folios inexistentes y ajenos es idéntica. Los datos de prueba son independientes de la base comercial.

Validación local con 27 pruebas de WhatsApp, permisos, administración y compatibilidad. Revisión visual en Chrome a 1280 y 390 píxeles. Falta verificar en PostgreSQL del servidor y con Meta. No se ha desplegado.
