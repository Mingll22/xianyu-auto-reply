from fastapi import APIRouter, Depends, HTTPException
from common.schemas.product_intelligence import ProductSearchInput, ProductSearchResponse, ProductOut, CategoryOut
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService
from app.api import deps
from common.models import User
router=APIRouter(prefix="/product-intelligence",tags=["商品情报"])
def service(): return ProductIntelligenceService()
def fail(exc): raise HTTPException(status_code=503 if exc.code.endswith(("TIMEOUT","UNAVAILABLE","NOT_CONFIGURED")) else 502,detail={"code":exc.code,"message":"商品情报服务暂不可用"})
@router.get("/health")
async def health(_:User=Depends(deps.get_current_active_user)):
    try:return await service().health()
    except ProductIntelligenceError as e: fail(e)
@router.get("/categories/tree",response_model=list[CategoryOut])
async def tree(_:User=Depends(deps.get_current_active_user)):
    try:return await service().category_tree()
    except ProductIntelligenceError as e: fail(e)
@router.get("/categories/{category_id}",response_model=CategoryOut)
async def category(category_id:str,_:User=Depends(deps.get_current_active_user)):
    try:return await service().category(category_id)
    except ProductIntelligenceError as e: fail(e)
@router.post("/products/search",response_model=ProductSearchResponse)
async def search(payload:ProductSearchInput,_:User=Depends(deps.get_current_active_user)):
    try:return ProductSearchResponse(items=await service().search(payload))
    except ProductIntelligenceError as e: fail(e)
@router.get("/products/{product_id}",response_model=ProductOut)
async def product(product_id:str,_:User=Depends(deps.get_current_active_user)):
    try:return await service().product(product_id)
    except ProductIntelligenceError as e: fail(e)
