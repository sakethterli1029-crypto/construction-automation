"""Pydantic v2 row models mirroring every public table (Decimal-only numerics)."""
from app.models.cutover import (
    CutoverMaterialBaseline, CutoverProjectBaseline, CutoverSectionBoqBaseline,
    CutoverSubcontractorBaseline,
)
from app.models.masters import (
    CustomSection, EntityCreditLimit, MasterBoqItem, Project, RateAnalysisRecipe,
    SectionBoqAllocation, UserProjectAssignment, UserRole, WbsActivity, WbsDependency,
)
from app.models.procurement import (
    Material, MaterialConsumptionNorm, MaterialUnitConversion, ProjectSubcontractor,
    PurchaseOrder, PurchaseOrderLine, Subcontractor, SubcontractorWorkRate, Vendor,
)
from app.models.stream1_work_done import EmbEntry, WorkDoneStaging
from app.models.stream2_material import (
    MaterialInwardStaging, MaterialIssue, MaterialIssueStaging, MaterialReceipt,
)

from app.models.webhook import WhatsappWebhookEvent

# FK-safe insertion order; one model per public table.
ALL_MODELS = (
    EntityCreditLimit, RateAnalysisRecipe, UserRole, Vendor, Subcontractor, Project,
    UserProjectAssignment, MasterBoqItem, CustomSection, SectionBoqAllocation, WbsActivity,
    WbsDependency, Material, MaterialUnitConversion, MaterialConsumptionNorm, PurchaseOrder,
    PurchaseOrderLine, ProjectSubcontractor, SubcontractorWorkRate, CutoverProjectBaseline,
    CutoverSectionBoqBaseline, CutoverMaterialBaseline, CutoverSubcontractorBaseline,
    WorkDoneStaging, EmbEntry, MaterialInwardStaging, MaterialReceipt, MaterialIssueStaging,
    MaterialIssue, WhatsappWebhookEvent,
)
TABLE_ORDER = tuple(m.TABLE for m in ALL_MODELS)
