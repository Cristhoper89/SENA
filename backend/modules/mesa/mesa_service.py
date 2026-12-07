import asyncio
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.mailer import enviar_alerta_bajo_stock
from core.logger import logger
from modules.mesa.mesa_schema import MesaCreate, MesaUpdate, MesaFinalize
from modules.metodos_pagos.metodo_pago_service import reemplazar_desglose_pago

class MesaService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_all_mesas(self) -> list[dict]:
        logger.info("SQL Nativo: Consultando todas las mesas.")
        query = text("""
            SELECT
                mesa.id,
                mesa.nombre,
                mesa.estado,
                mesa.hora_inicio,
                mesa.tipo,
                mesa.id_mov,
                COALESCE(movimiento.id_cliente IS NOT NULL, FALSE) AS tiene_cliente
            FROM mesa
            LEFT JOIN movimiento ON movimiento.id = mesa.id_mov
            ORDER BY mesa.id ASC;
        """)
        result = await self.db.execute(query)
        return [dict(row) for row in result.mappings().all()]

    async def create_mesa(self, mesa_data: MesaCreate) -> dict:
        logger.info(f"SQL Nativo: Insertando mesa {mesa_data.estado}")

        query = text("""
            INSERT INTO mesa (nombre, estado, tipo)
            VALUES (:nombre, :estado, :tipo)
            RETURNING
                id,
                nombre,
                estado,
                hora_inicio,
                tipo,
                id_mov;
        """)
        try:
            result = await self.db.execute(query, {
                "nombre": mesa_data.nombre,
                "estado": mesa_data.estado,
                "tipo": mesa_data.tipo
            })
            await self.db.commit()
            return dict(result.mappings().first())
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error al insertar mesa: {str(e)}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error interno del servidor.")
        
    async def update_mesa(self, target_mesa_id: int, mesa_update: MesaUpdate, current_user: dict) -> dict:
        logger.info(f"Usuario '{current_user['username']}' intenta modificar la mesa ID: {target_mesa_id}")

        # Verificar que el usuario objetivo realmente exista en PostgreSQL
        check = await self.db.execute(text("SELECT id FROM mesa WHERE id = :id;"), {"id": target_mesa_id})
        if not check.first():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa a modificar no existe.")

        # Construcción dinámica de la sentencia UPDATE con SQL Puro
        update_fields = []
        params = {"id": target_mesa_id}

        if mesa_update.estado is not None:
            update_fields.append("estado = :estado")
            params["estado"] = mesa_update.estado

        if mesa_update.nombre is not None:
            update_fields.append("nombre = :nombre")
            params["nombre"] = mesa_update.nombre

        if mesa_update.hora_inicio is not None:
            update_fields.append("hora_inicio = :hora_inicio")
            params["hora_inicio"] = mesa_update.hora_inicio

        if mesa_update.tipo is not None:
            update_fields.append("tipo = :tipo")
            params["tipo"] = mesa_update.tipo

        if mesa_update.id_mov is not None:
            update_fields.append("id_mov = :id_mov")
            params["id_mov"] = mesa_update.id_mov

        if not update_fields:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No se enviaron datos para actualizar.")

        # Unificar campos en el string de SQL Nativo
        query_str = f"""
            UPDATE mesa 
            SET {', '.join(update_fields)} 
            WHERE id = :id 
            RETURNING id, nombre, estado, hora_inicio, tipo, id_mov;
        """
        
        try:
            result = await self.db.execute(text(query_str), params)
            await self.db.commit()
            return dict(result.mappings().first())
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error crítico en actualización SQL: {str(e)}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error al procesar los datos.")

    async def delete_mesa(self, target_mesa_id: int) -> None:
        try:
            mesa = (await self.db.execute(
                text("SELECT id, estado, id_mov FROM mesa WHERE id = :id FOR UPDATE;"),
                {"id": target_mesa_id},
            )).mappings().first()
            if not mesa:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa no existe.")
            if mesa["estado"] is not False or mesa["id_mov"] is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Solo se pueden eliminar mesas disponibles y sin movimientos activos.",
                )

            barra = (await self.db.execute(
                text("SELECT 1 FROM barra WHERE id_mesa = :id LIMIT 1;"),
                {"id": target_mesa_id},
            )).first()
            if barra:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="No se puede eliminar una mesa con movimientos de barra asociados.",
                )

            deleted = (await self.db.execute(
                text("""
                    DELETE FROM mesa
                    WHERE id = :id AND estado = FALSE AND id_mov IS NULL
                    RETURNING id;
                """),
                {"id": target_mesa_id},
            )).first()
            if not deleted:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="La mesa cambió de estado y no se pudo eliminar.",
                )

            await self.db.commit()
        except HTTPException:
            await self.db.rollback()
            raise
        except IntegrityError as error:
            await self.db.rollback()
            logger.warning(f"No se pudo eliminar la mesa {target_mesa_id} por registros relacionados: {error}")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No se puede eliminar esta mesa porque tiene registros asociados.",
            ) from error
        except Exception as error:
            await self.db.rollback()
            logger.error(f"Error al eliminar la mesa {target_mesa_id}: {str(error)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No fue posible eliminar la mesa.",
            ) from error

    async def cambiar_estado_mesa(
        self,
        target_mesa_id: int,
        estado: bool,
        id_cliente: UUID | None = None,
    ) -> dict:
        logger.info(f"Intentando cambiar el estado de la mesa ID: {target_mesa_id}")

        mesa_result = await self.db.execute(
            text("SELECT id, tipo, estado, id_mov FROM mesa WHERE id = :id FOR UPDATE;"),
            {"id": target_mesa_id},
        )
        mesa = mesa_result.mappings().first()
        if not mesa:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa a desactivar no existe.")

        try:
            movimiento_id = mesa["id_mov"]

            should_create_movement = estado and (
                (mesa["tipo"] == "mesa" and movimiento_id is None)
                or (mesa["tipo"] == "barra" and mesa["estado"] is not True)
            )

            if should_create_movement:
                caja = (await self.db.execute(
                    text("""
                        SELECT id
                        FROM caja
                        WHERE LOWER(TRIM(estado::text)) = 'abierta'
                        ORDER BY id DESC
                        LIMIT 1
                        FOR UPDATE;
                    """)
                )).first()
                if not caja:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="No hay una caja abierta para iniciar la mesa.",
                    )

                movimiento = (await self.db.execute(text("""
                    INSERT INTO movimiento (
                        estado, propina, domicilio, total, id_caja, metodo,
                        id_cliente, "fecha-hora"
                    )
                    VALUES (
                        TRUE, 0, 0, 0, :id_caja, 'Efectivo',
                        :id_cliente, CURRENT_TIMESTAMP
                    )
                    RETURNING id;
                """), {"id_caja": caja.id, "id_cliente": id_cliente})).first()
                movimiento_id = movimiento.id

                if mesa["tipo"] == "barra":
                    await self.db.execute(
                        text("INSERT INTO barra (id_mesa, id_movimiento) VALUES (:id_mesa, :id_movimiento);"),
                        {"id_mesa": target_mesa_id, "id_movimiento": movimiento_id},
                    )

            result = await self.db.execute(text("""
                UPDATE mesa
                SET estado = :estado,
                    hora_inicio = CASE WHEN :estado THEN COALESCE(hora_inicio, CURRENT_TIMESTAMP) ELSE NULL END,
                    id_mov = :id_mov
                WHERE id = :id
                RETURNING id, nombre, estado, hora_inicio, tipo, id_mov;
            """), {
                "id": target_mesa_id,
                "estado": estado,
                "id_mov": movimiento_id if mesa["tipo"] == "mesa" else None,
            })
            await self.db.commit()
            return dict(result.mappings().first())
        except HTTPException:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error crítico al cambiar el estado de la mesa: {str(e)}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error al procesar los datos.")

    async def activar_mesa_por_qr(
        self,
        target_mesa_id: int,
        id_cliente: UUID | None = None,
    ) -> dict:
        mesa = (await self.db.execute(
            text("SELECT id, tipo, estado, id_mov FROM mesa WHERE id = :id FOR UPDATE;"),
            {"id": target_mesa_id},
        )).mappings().first()
        if mesa is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa del código QR no existe.")
        if mesa["tipo"] != "mesa":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Los pedidos por QR están disponibles para mesas, no para la barra.",
            )

        if mesa["estado"] is True and mesa["id_mov"] is not None:
            movement = (await self.db.execute(
                text("""
                    SELECT id, estado, id_cliente
                    FROM movimiento
                    WHERE id = :id
                    FOR UPDATE;
                """),
                {"id": mesa["id_mov"]},
            )).mappings().first()
            if movement is None or movement["estado"] is not True:
                await self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="La mesa ya no tiene una cuenta activa.",
                )

            if movement["id_cliente"] is None and id_cliente is not None:
                await self.db.execute(
                    text("""
                        UPDATE movimiento
                        SET id_cliente = :id_cliente
                        WHERE id = :id AND id_cliente IS NULL;
                    """),
                    {"id": movement["id"], "id_cliente": id_cliente},
                )
                await self.db.commit()
                return dict(mesa)

            if movement["id_cliente"] == id_cliente and id_cliente is not None:
                await self.db.commit()
                return dict(mesa)

            await self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Esta mesa ya está vinculada con otro cliente.",
            )

        if mesa["id_mov"] is not None:
            await self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Esta mesa no está disponible para vincularse.",
            )

        return await self.cambiar_estado_mesa(target_mesa_id, True, id_cliente)

    async def cerrar_mesa(self, target_mesa_id: int) -> dict:
        logger.info(f"Intentando cerrar la mesa ID: {target_mesa_id}")

        mesa = (await self.db.execute(
            text("SELECT id, tipo, id_mov FROM mesa WHERE id = :id FOR UPDATE;"),
            {"id": target_mesa_id},
        )).mappings().first()
        if not mesa:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa a cerrar no existe.")

        movement_ids = []

        if mesa["tipo"] == "mesa" and mesa["id_mov"] is not None:
            movement_ids = [mesa["id_mov"]]
        elif mesa["tipo"] == "barra":
            rows = (await self.db.execute(
                text("SELECT id_movimiento FROM barra WHERE id_mesa = :id_mesa;"),
                {"id_mesa": target_mesa_id},
            )).all()
            movement_ids = [row.id_movimiento for row in rows]

        try:
            if movement_ids:
                movement_ids = list(dict.fromkeys(movement_ids))

                await self.db.execute(
                    text("""
                        UPDATE movimiento
                        SET estado = FALSE, total = 0, propina = 0, domicilio = 0
                        WHERE id = ANY(:movement_ids);
                    """),
                    {"movement_ids": movement_ids},
                )

                await self.db.execute(
                    text("""
                        DELETE FROM mesa_consumo_ingredientes
                        WHERE id_mesa_consumo IN (
                            SELECT id
                            FROM mesa_consumo
                            WHERE id_mov = ANY(:movement_ids)
                        );
                    """),
                    {"movement_ids": movement_ids},
                )
                await self.db.execute(
                    text("DELETE FROM mesa_consumo WHERE id_mov = ANY(:movement_ids);"),
                    {"movement_ids": movement_ids},
                )

                await self.db.execute(
                    text("UPDATE mesa SET id_mov = NULL WHERE id = :id;"),
                    {"id": target_mesa_id},
                )

                await self.db.execute(
                    text("DELETE FROM barra WHERE id_mesa = :id_mesa AND id_movimiento = ANY(:movement_ids);"),
                    {"id_mesa": target_mesa_id, "movement_ids": movement_ids},
                )

            result = await self.db.execute(text("""
                UPDATE mesa
                SET estado = false, hora_inicio = NULL, id_mov = NULL
                WHERE id = :id
                RETURNING id, nombre, estado, hora_inicio, tipo, id_mov;
            """), {"id": target_mesa_id})

            await self.db.commit()
            return dict(result.mappings().first())
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error crítico al cerrar la mesa: {str(e)}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error al procesar los datos.")
        
    async def _decrementar_stock_productos(self, movement_ids: list[int]) -> list[dict]:
        if not movement_ids:
            return []

        locked_movement_ids = (await self.db.execute(text("""
            SELECT id
            FROM movimiento
            WHERE id = ANY(:movement_ids)
            ORDER BY id
            FOR UPDATE;
        """), {"movement_ids": movement_ids})).scalars().all()
        if not locked_movement_ids:
            return []

        consumed_products = (await self.db.execute(text("""
            SELECT id_producto, SUM(cantidad)::INTEGER AS cantidad
            FROM mesa_consumo
            WHERE id_mov = ANY(:movement_ids)
            GROUP BY id_producto
            ORDER BY id_producto;
        """), {"movement_ids": locked_movement_ids})).mappings().all()
        if not consumed_products:
            return []

        product_ids = [row["id_producto"] for row in consumed_products]
        product_rows = (await self.db.execute(text("""
            SELECT id, nombre, cantidad, stock_minimo
            FROM productos
            WHERE id = ANY(:product_ids)
            ORDER BY id
            FOR UPDATE;
        """), {"product_ids": product_ids})).mappings().all()

        products_by_id = {row["id"]: row for row in product_rows}
        low_stock_products = []
        for consumed in consumed_products:
            product = products_by_id.get(consumed["id_producto"])
            if product is None or product["cantidad"] is None:
                continue

            previous_quantity = int(product["cantidad"])
            minimum_quantity = int(product["stock_minimo"] or 0)
            remaining_quantity = previous_quantity - int(consumed["cantidad"] or 0)
            if previous_quantity > minimum_quantity and remaining_quantity <= minimum_quantity:
                low_stock_products.append({
                    "nombre": product["nombre"] or f"Producto #{product['id']}",
                    "cantidad": remaining_quantity,
                    "stock_minimo": minimum_quantity,
                })

        await self.db.execute(text("""
            UPDATE productos AS p
            SET cantidad = p.cantidad - consumed.cantidad
            FROM (
                SELECT id_producto, SUM(cantidad)::INTEGER AS cantidad
                FROM mesa_consumo
                WHERE id_mov = ANY(:movement_ids)
                GROUP BY id_producto
            ) AS consumed
            WHERE p.id = consumed.id_producto
              AND p.cantidad IS NOT NULL;
        """), {"movement_ids": locked_movement_ids})
        return low_stock_products

    async def _enviar_alertas_stock_bajo(self, products: list[dict]) -> None:
        if not products:
            return

        try:
            configuration_result = await self.db.execute(text("""
                SELECT alerta_bajo_stock
                FROM configuracion
                WHERE id = 1;
            """))
            alerts_enabled = configuration_result.scalar_one_or_none()
        except Exception as error:
            logger.error(f"No se pudo consultar la configuración de alertas de stock: {error}")
            return

        if alerts_enabled is not True:
            if alerts_enabled is None:
                logger.warning("No se encontró la configuración de alertas de stock; no se enviaron correos.")
            return

        try:
            recipients_result = await self.db.execute(text("""
                SELECT DISTINCT u.email
                FROM users u
                JOIN roles r ON r.id = u.role_id
                WHERE r.name IN ('Administrador', 'Cajero')
                  AND u.is_active = TRUE
                  AND NULLIF(BTRIM(u.email), '') IS NOT NULL
                  AND LOWER(BTRIM(u.email)) <> LOWER(:sender_email);
            """), {"sender_email": settings.GMAIL_USER})
            recipient_emails = [
                row["email"]
                for row in recipients_result.mappings().all()
            ]
        except Exception as error:
            logger.error(f"No se pudieron consultar los correos de administradores y cajeros para alertas de stock: {error}")
            return

        if not recipient_emails:
            logger.warning("No hay administradores ni cajeros activos con correo para recibir alertas de stock.")
            return

        results = await asyncio.gather(
            *(
                asyncio.to_thread(enviar_alerta_bajo_stock, email, products)
                for email in recipient_emails
            ),
            return_exceptions=True,
        )
        for email, result in zip(recipient_emails, results):
            if isinstance(result, Exception):
                logger.error(f"No se pudo enviar la alerta de bajo stock a {email}: {result}")
            else:
                logger.info(f"Alerta de bajo stock enviada a {email}.")

    async def finalizar_mesa(self, mesa_id: int, data: MesaFinalize) -> dict:
        try:
            mesa = (await self.db.execute(text("SELECT id, tipo, id_mov FROM mesa WHERE id = :id FOR UPDATE;"), {"id": mesa_id})).mappings().first()
            if not mesa:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La mesa no existe.")

            movimiento = None
            low_stock_products = []
            if mesa["tipo"] == "mesa":
                if mesa["id_mov"] is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="La mesa no tiene un movimiento activo asociado.",
                    )

                low_stock_products = await self._decrementar_stock_productos([mesa["id_mov"]])

                update_fields = [
                    "estado = TRUE",
                    "propina = :propina",
                    "domicilio = :domicilio",
                    "total = :total",
                    "metodo = :metodo",
                ]
                params = {
                    "id": mesa["id_mov"],
                    "propina": data.propina,
                    "domicilio": data.domicilio,
                    "total": data.total,
                    "metodo": data.metodo,
                }
                if data.id_caja is not None:
                    update_fields.append("id_caja = :id_caja")
                    params["id_caja"] = data.id_caja

                movimiento = (await self.db.execute(text(f"""
                    UPDATE movimiento
                    SET {', '.join(update_fields)}
                    WHERE id = :id
                    RETURNING id, estado, propina, domicilio, total, id_caja, metodo, id_cliente, id_mesero, "fecha-hora" AS fecha_hora;
                """), params)).mappings().first()
                if movimiento is None:
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="El movimiento de la mesa no existe.")
            else:
                movement_ids = (await self.db.execute(
                    text("SELECT id_movimiento FROM barra WHERE id_mesa = :mesa_id FOR UPDATE;"),
                    {"mesa_id": mesa_id},
                )).scalars().all()

                if data.id_movimiento is not None:
                    if data.id_movimiento not in movement_ids:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="El movimiento no pertenece a esta barra.",
                        )

                low_stock_products = await self._decrementar_stock_productos(movement_ids)

                if data.id_movimiento is not None:
                    update_fields = [
                        "estado = TRUE",
                        "propina = :propina",
                        "domicilio = :domicilio",
                        "total = :total",
                        "metodo = :metodo",
                    ]
                    params = {
                        "id": data.id_movimiento,
                        "propina": data.propina,
                        "domicilio": data.domicilio,
                        "total": data.total,
                        "metodo": data.metodo,
                    }
                    if data.id_caja is not None:
                        update_fields.append("id_caja = :id_caja")
                        params["id_caja"] = data.id_caja

                    await self.db.execute(text(f"""
                        UPDATE movimiento
                        SET {', '.join(update_fields)}
                        WHERE id = :id;
                    """), params)

                other_movement_ids = [
                    movement_id
                    for movement_id in movement_ids
                    if movement_id != data.id_movimiento
                ]
                if other_movement_ids:
                    await self.db.execute(text("""
                        UPDATE movimiento m
                        SET estado = TRUE,
                            total = COALESCE((
                                SELECT SUM(mc.subtotal)
                                FROM mesa_consumo mc
                                WHERE mc.id_mov = m.id
                            ), 0) + COALESCE(m.propina, 0) + COALESCE(m.domicilio, 0)
                        WHERE m.id = ANY(:movement_ids)
                          AND EXISTS (
                              SELECT 1 FROM mesa_consumo mc
                              WHERE mc.id_mov = m.id
                          );
                    """), {"movement_ids": other_movement_ids})

                empty_movement_ids = (await self.db.execute(text("""
                    DELETE FROM barra b
                    WHERE b.id_mesa = :mesa_id
                      AND NOT EXISTS (
                          SELECT 1 FROM mesa_consumo mc
                          WHERE mc.id_mov = b.id_movimiento
                      )
                    RETURNING b.id_movimiento;
                """), {"mesa_id": mesa_id})).scalars().all()

                if empty_movement_ids:
                    await self.db.execute(
                        text("DELETE FROM movimiento WHERE id = ANY(:movement_ids);"),
                        {"movement_ids": empty_movement_ids},
                    )

                await self.db.execute(
                    text("DELETE FROM barra WHERE id_mesa = :mesa_id;"),
                    {"mesa_id": mesa_id},
                )

            movimiento_id_pago = mesa["id_mov"] if mesa["tipo"] == "mesa" else data.id_movimiento
            if movimiento_id_pago is not None:
                await reemplazar_desglose_pago(
                    self.db,
                    movimiento_id_pago,
                    data.metodo,
                    data.pagos,
                    data.total,
                )

            await self.db.execute(text("""
                UPDATE mesa
                SET id_mov = NULL, estado = FALSE, hora_inicio = NULL
                WHERE id = :mesa_id;
            """), {"mesa_id": mesa_id})
            await self.db.commit()
            await self._enviar_alertas_stock_bajo(low_stock_products)
            return dict(movimiento) if movimiento is not None else {
                "id": mesa_id,
                "estado": False,
                "id_mov": None,
            }
        except HTTPException:
            await self.db.rollback()
            raise
        except Exception as exc:
            await self.db.rollback()
            logger.error(f"Error al finalizar mesa {mesa_id}: {exc}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="No fue posible crear el movimiento y cerrar la cuenta.")