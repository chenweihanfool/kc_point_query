def classFactory(iface):
    from .kc_point_query import KcPointQueryPlugin
    return KcPointQueryPlugin(iface)
