import re
import unicodedata
from collections import defaultdict


def normalize(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()

def _tokens(text):
    """
    Normaliza palabras y elimina plurales sencillos en español.
    Ejemplos:
      yogures -> yogur
      desnatados -> desnatado
      manzanas -> manzana
    """
    words = normalize(text).split()
    result = set()

    for word in words:
        if len(word) > 4 and word.endswith("es"):
            word = word[:-2]
        elif len(word) > 3 and word.endswith("s"):
            word = word[:-1]

        result.add(word)

    return result



def product_matches_query(query, product):
    """
    Comprueba que el producto buscado sea el producto principal
    y no simplemente un ingrediente de otro alimento.
    """
    query_tokens = _tokens(query)

    name = (
        product.get("normalized_name")
        or product.get("name")
        or ""
    )

    # Conservar el orden de las palabras.
    query_words = normalize(query).split()
    product_words = normalize(name).split()

    if not query_words or not product_words:
        return False

    # Convertir a conjuntos solo para comprobar coincidencias.
    product_tokens = _tokens(name)

    if not query_tokens or not product_tokens:
        return False

    # Obtener la categoría principal.
    category_tokens = _tokens(query_words[0])

    if not category_tokens:
        return False

    category = next(iter(category_tokens))

    # La categoría debe ser la primera palabra del producto.
    first_product_tokens = _tokens(product_words[0])

    if not first_product_tokens or category not in first_product_tokens:
        return False

    # Todos los términos de la búsqueda deben aparecer.
    if not query_tokens.issubset(product_tokens):
        return False

    return True




def filter_relevant_products(query, products):
    """
    Devuelve únicamente productos que contienen todos
    los términos especificados en la búsqueda.
    """
    return [
        product
        for product in products
        if product_matches_query(query, product)
    ]


def parse_list(text):
    parts = re.split(r"[,;\n]+", text or "")
    return list(dict.fromkeys(
        p.strip(" -•\t") for p in parts if p.strip(" -•\t")
    ))


def _date_key(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value or "")


def _package_signature(product):
    """
    Identificador conservador para comparar envases en una cesta.

    No basta con que dos productos tengan el mismo nombre:
    también deben tener el mismo tamaño de envase.
    """
    canonical = (product.get("canonical_key") or "").strip()

    if canonical:
        product_id = ("canonical", canonical)
    else:
        name = normalize(
            product.get("normalized_name") or product.get("name") or ""
        )
        if not name:
            return None
        product_id = ("name", name)

    raw_size = str(product.get("package_size") or "").strip().lower()
    match = re.search(
        r"([0-9]+(?:[.,][0-9]+)?)\s*(kg|g|l|ml|ud|uds|unidad|unidades)",
        raw_size,
    )
    if match:
        amount = float(match.group(1).replace(",", "."))
        size_unit = match.group(2)
        if size_unit == "kg":
            package_size = f"{amount * 1000:g}g"
        elif size_unit == "l":
            package_size = f"{amount * 1000:g}ml"
        elif size_unit in {"ud", "uds", "unidad", "unidades"}:
            package_size = f"{amount:g}unidad"
        else:
            package_size = f"{amount:g}{size_unit}"
    else:
        package_size = normalize(raw_size)

    unit = normalize(product.get("unit") or "")
    if not package_size or not unit:
        return None
    return product_id, package_size, unit


def _dedup_text(value):
    value = str(value or "").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(
        c for c in value
        if not unicodedata.combining(c)
    )
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def _dedup_price(product):
    price = product.get("pack_price")

    if price is None:
        price = product.get("price")

    if price is None:
        return None

    try:
        return round(float(price), 2)
    except (TypeError, ValueError):
        return str(price)


def deduplicate_products(products):
    """
    Elimina registros repetidos del mismo producto en una tienda.
    Conserva el registro más reciente.
    """
    unique = {}

    for product in products:
        store = _dedup_text(
            product.get("supermarket") or product.get("store")
        )
        name = _dedup_text(
            product.get("normalized_name") or product.get("name")
        )

        if not store or not name:
            continue

        identity = (
            store,
            name,
            _dedup_text(product.get("brand")),
            _dedup_text(product.get("package_size")),
            _dedup_text(product.get("unit")),
            _dedup_price(product),
        )

        current = unique.get(identity)

        if (
            current is None
            or _date_key(product.get("captured_at"))
            > _date_key(current.get("captured_at"))
        ):
            unique[identity] = product

    return list(unique.values())

def build_product_options(products):
    """
    Devuelve referencias individuales, sin mezclar supermercados.
    """
    products = deduplicate_products(products)

    options = []

    for product in products:
        name = product.get("name") or "Producto sin nombre"

        options.append({
            "name": name,
            "brand": product.get("brand"),
            "package_size": product.get("package_size"),
            "unit": product.get("unit"),
            "supermarket": product.get("supermarket"),
            "product": product,
        })

    options.sort(
        key=lambda option: (
            normalize(option.get("supermarket") or ""),
            normalize(option.get("name") or ""),
            normalize(option.get("package_size") or ""),
        )
    )

    return options


def compare_shopping_list(items, stores, queried):
    """
    Compara precios por unidad homogénea y calcula los totales de envase.

    La cesta solo tiene un ganador si existen al menos dos supermercados
    que ofrecen referencias y tamaños de envase equivalentes para todos
    los productos de la lista.
    """
    output = []

    for entry in queried:
        prices = entry.get("prices", [])
        by_store = defaultdict(list)

        for product in prices:
            if product.get("supermarket") in stores:
                by_store[product["supermarket"]].append(product)

        store_prices = {}

        for store, candidates in by_store.items():
            # Primero priorizamos la fecha más reciente.
            candidates.sort(
                key=lambda p: _date_key(p.get("captured_at")),
                reverse=True,
            )

            # Después priorizamos la coincidencia y fecha
            candidates.sort(
                key=lambda p: int(p.get("_match_score", 0) or 0),
                reverse=True,
            )

            # La selección del usuario ya ha determinado la referencia.
            # Si hay registros duplicados, conservamos el mejor candidato.
            store_prices[store] = candidates[0]


        # Comparación por precio de referencia normalizado (€/kg, €/l o €/unidad).
        # Permite comparar marcas y tamaños de envase distintos sin afirmar que
        # se trata del mismo SKU.
        candidates = {
            store: product
            for store, product in store_prices.items()
            if product.get("unit_price") is not None
            and product.get("unit")
            and float(product.get("_match_score", 0) or 0) > 0
        }
        groups = defaultdict(dict)
        for store, product in candidates.items():
            groups[str(product.get("unit")).strip().lower()][store] = product

        comparable = max(groups.values(), key=len) if groups else {}
        units = {str(p["unit"]).strip().lower() for p in comparable.values()}
        can_compare = len(comparable) >= 2 and len(units) == 1
        cheapest = (
            min(comparable, key=lambda store: comparable[store]["unit_price"])
            if can_compare else None
        )
        unit_values = (
            [float(p["unit_price"]) for p in comparable.values()]
            if can_compare else []
        )
        savings = (
            round(max(unit_values) - min(unit_values), 2)
            if len(unit_values) >= 2 else None
        )

        output.append({
            "query": entry["query"],
            "store_prices": store_prices,
            "cheapest": cheapest,
            "savings": savings,
            "comparison_unit": next(iter(units)) if can_compare else None,
            "comparison_method": "precio_referencia" if can_compare else None,
            "comparison_is_exact_product": bool(
                can_compare and len({
                    (p.get("canonical_key") or normalize(
                        p.get("normalized_name") or p.get("name") or ""
                    ), normalize(p.get("package_size") or ""))
                    for p in comparable.values()
                }) == 1
            ),
        })

    # Totales de envases encontrados por supermercado.
    totals = {}

    for store in stores:
        found = []
        missing = []

        for item in output:
            product = item["store_prices"].get(store)
            pack_price = product.get("pack_price") if product else None

            if pack_price is None and product:
                # Compatibilidad con registros antiguos.
                if product.get("unit") == "envase":
                    pack_price = product.get("unit_price")

            if pack_price is not None:
                found.append((item["query"], pack_price))
            else:
                missing.append(item["query"])

        totals[store] = {
            "total": round(sum(value for _, value in found), 2),
            "found": len(found),
            "missing": missing,
        }

    # Comprobación estricta de equivalencia de la cesta.
    #
    # Para cada producto se agrupan las tiendas que tienen exactamente
    # la misma referencia, tamaño de envase y unidad.
    #
    # Después se calcula la intersección de tiendas que cumplen esa
    # condición en TODOS los productos de la lista.
    comparable_stores = None
    basket_comparison_reasons = []

    if not output:
        basket_comparison_reasons.append("La lista está vacía.")
    else:
        for item in output:
            signatures = defaultdict(set)

            for store, product in item["store_prices"].items():
                signature = _package_signature(product)

                if signature is not None:
                    signatures[signature].add(store)

            valid_groups = [
                stores_with_product
                for stores_with_product in signatures.values()
                if len(stores_with_product) >= 2
            ]

            stores_for_item = (
                max(valid_groups, key=len)
                if valid_groups
                else set()
            )

            if not stores_for_item:
                basket_comparison_reasons.append(
                    f"No hay dos tiendas con la misma referencia y "
                    f"formato para «{item['query']}»."
                )

            if comparable_stores is None:
                comparable_stores = set(stores_for_item)
            else:
                comparable_stores.intersection_update(stores_for_item)

    comparable_stores = comparable_stores or set()

    # Solo se declara ganador si las mismas dos o más tiendas pueden
    # compararse en todos los productos de la cesta.
    eligible = [
        store
        for store in comparable_stores
        if totals.get(store, {}).get("found") == len(output)
    ]

    best_total = (
        min(eligible, key=lambda store: totals[store]["total"])
        if len(eligible) >= 2
        else None
    )

    basket_comparable = best_total is not None

    if len(comparable_stores) < 2 and output:
        basket_comparison_reasons.append(
            "No hay al menos dos supermercados que compartan "
            "referencias y formatos equivalentes en toda la lista."
        )

    return {
        "items": output,
        "totals": totals,
        "best_total": best_total,
        "item_count": len(output),
        "basket_comparable": basket_comparable,
        "basket_comparable_stores": sorted(comparable_stores),
        "basket_comparison_reasons": list(dict.fromkeys(
            basket_comparison_reasons
        )),
    }


def format_comparison(result):
    lines = ["🛒 *Comparativa de tu lista*"]

    for item in result["items"]:
        lines.append(f"\n*{item['query']}*")

        if not item["store_prices"]:
            lines.append(
                "  No hay precios recientes disponibles para este producto."
            )
            continue

        for store, product in sorted(
            item["store_prices"].items(),
            key=lambda kv: (
                kv[1].get("pack_price") is None,
                kv[1].get("pack_price") or float("inf"),
            ),
        ):
            pack_price = product.get("pack_price")

            if pack_price is None and product.get("unit") == "envase":
                pack_price = product.get("unit_price")

            captured_at = product.get("captured_at")

            age = (
                captured_at.strftime("%d/%m/%Y")
                if hasattr(captured_at, "strftime")
                else str(captured_at or "fecha desconocida")
            )

            raw_data = product.get("raw_data") or {}

            if raw_data.get("date_estimated"):
                age += " (estimada)"

            # Mostrar el nombre exacto del producto seleccionado.
            product_name = product.get("name")
            if product_name:
                lines.append(
                    f"      Referencia: {product_name}"
                )

            location_label = raw_data.get("location_label")
            source = product.get("source") or "fuente no identificada"

            if pack_price is not None:
                lines.append(
                    f"  • *{store}*: envase *{pack_price:.2f} €* "
                    f"— dato {age} — fuente: {source}"
                )
            else:
                lines.append(
                    f"  • *{store}*: precio de envase no disponible "
                    f"— dato {age} — fuente: {source}"
                )

            # La ubicación se imprime debajo del supermercado al que pertenece.
            if location_label:
                lines.append(
                    f"      Ubicación: {location_label}; "
                    "no es una tarifa exacta de tu CP."
                )
            elif raw_data.get(
                "location_scope"
            ) == "web_catalog_for_requested_postal_code_unverified":
                lines.append(
                    "      Precio observado en la web; la tienda/zona "
                    "de entrega no ha podido verificarse."
                )

            if (
                product.get("unit_price") is not None
                and product.get("unit")
                and str(product.get("unit")).lower() != "envase"
            ):
                lines.append(
                    f"      Precio de referencia: "
                    f"{product['unit_price']:.2f} €/{product['unit']}"
                )

        if item["cheapest"]:
            lines.append(
                f"  Más barato por {item['comparison_unit']}: "
                f"*{item['cheapest']}* (precio de referencia)"
            )
            if not item.get("comparison_is_exact_product"):
                lines.append(
                    "  Comparación por unidad normalizada; pueden variar "
                    "la marca, referencia o tamaño del envase."
                )
        else:
            lines.append(
                "  No comparo un ganador: faltan precios de referencia "
                "equivalentes."
            )

        if item["savings"] is not None:
            lines.append(
                f"  Diferencia por unidad de referencia: "
                f"{item['savings']:.2f} €/{item['comparison_unit']}"
            )

        # Informa cuando hay precios con unidades distintas que no entran
        # en el grupo comparado (por ejemplo, €/kg frente a €/unidad).
        known_units = {
            str(product.get("unit")).strip().lower()
            for product in item["store_prices"].values()
            if product.get("unit") and product.get("unit_price") is not None
        }
        if len(known_units) > 1:
            lines.append(
                "  Algunas tiendas no entran en esta comparación porque "
                "publican una unidad distinta; no comparo €/kg con €/unidad."
            )

    lines.append("\n*Coste total por supermercado (precios de envase)*")

    for store, data in sorted(
        result["totals"].items(),
        key=lambda kv: kv[1]["total"],
    ):
        if data["found"] == result["item_count"]:
            lines.append(
                f"  • {store}: *{data['total']:.2f} €* "
                f"(precios encontrados para todos los productos)"
            )
        elif data["found"]:
            lines.append(
                f"  • {store}: {data['total']:.2f} € de "
                f"{result['item_count']} productos; faltan: "
                f"{', '.join(data['missing'])}"
            )
        else:
            lines.append(f"  • {store}: sin precios para la lista")

    if result.get("best_total"):
        lines.append(
            f"\n🏆 *Menor coste de la cesta comparable: "
            f"{result['best_total']}*"
        )
    else:
        complete = [
            store
            for store, data in result["totals"].items()
            if data["found"] == result["item_count"]
            and result["item_count"] > 0
        ]

        if complete:
            lines.append(
                "\nℹ️ Hay listas completas, pero no declaro una ganadora: "
                "no se ha podido verificar que las tiendas vendan "
                "exactamente las mismas referencias y tamaños de envase."
            )
        else:
            lines.append(
                "\nℹ️ Los totales mostrados son sumas orientativas de "
                "los envases encontrados. No se comparan como una cesta "
                "equivalente porque faltan productos o formatos coincidentes."
            )

    no_data = {
        store
        for store, data in result["totals"].items()
        if data["found"] == 0
    }

    if "Lidl" in no_data:
        lines.append(
            "\nℹ️ Lidl: no se ha obtenido ninguna oferta verificable "
            "para esta búsqueda. El buscador público puede cambiar o "
            "no devolver precios para todos los productos."
        )

    if no_data.intersection({"Alcampo", "Carrefour"}):
        lines.append(
            "\nℹ️ En Alcampo/Carrefour no se ha podido recuperar un "
            "precio verificable. La web puede bloquear la consulta "
            "o no mostrar los datos del producto."
        )

    lines.append(
        "\nFuente y fecha indicadas por producto. Los precios pueden "
        "variar según zona y disponibilidad."
    )

    return "\n".join(lines)