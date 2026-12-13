from .start import router as start_router
from .topup import router as topup_router
from .change_password import router as change_password_router
from .wallet import router as wallet_router
from .black_friday import router as black_friday_router
from .admin_settings import router as admin_settings_router
from .user_search import router as user_search_router
from .tutorials import router as tutorials_router
from .shop import router as shop_router
from .approval import router as approval_router
from .bot_provision import router as bot_provision_router
from .suspend import router as suspend_router
from .metered import router as metered_router
from .reseller_admin import router as reseller_admin_router

from .maintenance import router as maintenance_router
from .broadcast import router as broadcast_router

from .photo_fallback import router as photo_fallback_router

all_routers = [
    maintenance_router,
    # Before everything that takes photos or free text: while the superadmin
    # is collecting a broadcast, every message belongs to the queue.
    broadcast_router,
    start_router,
    topup_router,
    change_password_router,
    wallet_router,
    black_friday_router,
    admin_settings_router,
    suspend_router,
    metered_router,
    reseller_admin_router,
    user_search_router,
    tutorials_router,
    shop_router,
    approval_router,
    bot_provision_router,
    # Last: only ever sees what no earlier handler wanted.
    photo_fallback_router,
]
