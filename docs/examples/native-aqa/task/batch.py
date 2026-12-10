def reserve_batch(stock, seen, commands):
    next_stock, next_seen = stock.copy(), seen.copy()
    events = []
    for tenant, order, sku, quantity in commands:
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity")
        order_key = tenant, order
        request = sku, quantity
        if order_key in next_seen:
            if next_seen[order_key] != request:
                raise ValueError("conflict")
            continue
        stock_key = tenant, sku
        if stock_key not in next_stock:
            raise KeyError(stock_key)
        if next_stock[stock_key] < quantity:
            raise ValueError("stock")
        next_stock[stock_key] -= quantity
        next_seen[order_key] = request
        events.append((tenant, order, sku, quantity, next_stock[stock_key]))
    stock.update(next_stock)
    seen.update(next_seen)
    return events
