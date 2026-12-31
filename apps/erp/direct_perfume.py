"""Product-attached blend definitions; all inventory posting uses existing ERP services."""
from decimal import ROUND_CEILING, Decimal,ROUND_HALF_UP
from collections import defaultdict
from django.db import transaction
from rest_framework.exceptions import ValidationError,PermissionDenied
from apps.accounts.permissions import has
from . import models as m,services as s
from .category_utils import material_type,packaging_type,active_ingredient

def permit(user,*codes):
    if not any(has(user,c) for c in codes):raise PermissionDenied('This action is not permitted.')

def sale_branch(user,data):
    selected=s.location(user,data.get('branchId') or data.get('branchName'),'Branch')
    if not selected.isVirtual:return selected
    target=data.get('physicalBranchId')
    if not target:raise ValidationError('Select Branch 1 or Branch 2 before posting from the virtual branch.')
    physical=s.location(user,target,'Branch')
    if physical.isVirtual or not selected.physicalBranches.filter(pk=physical.pk).exists():raise ValidationError('Select an authorized physical branch linked to this virtual branch.')
    return physical

def recipe(user,rows):
    if not isinstance(rows,list) or not 2<=len(rows)<=100:raise ValidationError('Add two or more oil/solvent ingredients.')
    result=[];seen=set();total=Decimal(0);types=set()
    for row in rows:
        if not isinstance(row,dict):raise ValidationError('Invalid ingredient.')
        material=s.owned(m.Material,row.get('materialId'),user);kind=material_type(material)
        percentage=s.D(row.get('percentage'),True)
        if material.pk in seen:raise ValidationError('Each ingredient can be selected only once.')
        if not active_ingredient(material) or kind not in {'Perfume Oil','Solvent'}:raise ValidationError(f'{material.name}: choose an active oil or solvent measured in ml.')
        if percentage>100:raise ValidationError('Percentage cannot exceed 100%.')
        seen.add(material.pk);types.add(kind);total+=percentage
        normalized=dict(materialId=material.pk,percentage=str(percentage))
        if row.get('fragranceId'):
            fragrance=s.owned(m.Fragrance,row['fragranceId'],user)
            if kind!='Perfume Oil' or fragrance.status!='active' or fragrance.perfumeOilId_id!=material.pk:raise ValidationError('Select an active fragrance linked to this oil.')
            normalized['fragranceId']=fragrance.pk
        result.append(normalized)
    if total!=100:raise ValidationError(f'Formulation total must equal exactly 100%; current total {total}%.')
    if types!={'Perfume Oil','Solvent'}:raise ValidationError('Include at least one perfume oil and one solvent.')
    return result

def suggested_name(user, rows, bottle, kind):
    """Use the fragrance profiles in recipe order, never user-entered names."""
    names=[s.owned(m.Fragrance,r['fragranceId'],user).name for r in rows if r.get('fragranceId')]
    suffix=f" · {kind.replace('_',' ')} · {bottle.volumeMl.normalize():f} ml"
    return ' + '.join(names)[:160-len(suffix)].rstrip()+suffix

def available_product_name(user, base, instance=None):
    qs=m.Product.objects.filter(organization=user.organization,directBlend=True)
    if instance: qs=qs.exclude(pk=instance.pk)
    name=base
    counter=2
    while qs.filter(name__iexact=name).exists():
        suffix=f" ({counter})"
        name=base[:160-len(suffix)].rstrip()+suffix
        counter+=1
    return name

def formula_number(value):
    if value is None: return ''
    if not isinstance(value,str) or len(value.strip())>60:
        raise ValidationError({'formulaNo':'Enter a formula number of at most 60 characters.'})
    return value.strip()

def shared_solvent_configuration(materials):
    """Return the organization's sole usable solvent, without guessing stock usage."""
    candidates=[x for x in materials if active_ingredient(x) and material_type(x)=='Solvent']
    if len(candidates)==1:
        return candidates[0], ''
    if not candidates:
        return None, 'Configure one active solvent measured in ml in Raw Materials.'
    return None, 'Multiple active solvents are configured. Keep only the solvent used for all new fragrances active in Raw Materials.'

def shared_solvent(user):
    materials=m.Material.objects.filter(organization=user.organization,status='active',unit='ml').select_related('categoryRef','subcategoryRef')
    solvent,error=shared_solvent_configuration(materials)
    if error:
        raise ValidationError({'solventId':error})
    return solvent

def resolve_product_form(user, data):
    """Build the single-fragrance recipe from current master data.

    Explicit recipes remain supported for customer blends and existing clients.
    The automatic mode is only selected when the recipe key is omitted.
    """
    solvent=None
    if data.get('useSharedSolvent') is True:
        solvent=shared_solvent(user)
        if data.get('solventId') and str(data['solventId'])!=str(solvent.pk):
            raise ValidationError({'solventId':'The shared solvent has changed. Reload the fragrance catalogue before continuing.'})
    if 'recipe' in data:
        if solvent is not None:
            rows=recipe(user,data['recipe'])
            solvents=[r['materialId'] for r in rows if material_type(s.owned(m.Material,r['materialId'],user))=='Solvent']
            if solvents!=[solvent.pk]:
                raise ValidationError({'solventId':'Use only the shared solvent in the formulation. Reload the fragrance catalogue.'})
            return {**data,'recipe':rows}
        return dict(data)
    from .pricing import TYPES
    fragrance=s.owned(m.Fragrance,data.get('fragranceId'),user)
    oil=fragrance.perfumeOilId
    if (fragrance.status!='active' or oil.organization_id!=user.organization_id
            or not active_ingredient(oil) or material_type(oil)!='Perfume Oil'):
        raise ValidationError({'fragranceId':'Choose an active fragrance linked to an active perfume oil measured in ml.'})
    bottle=s.owned(m.BottleSize,data.get('bottleSizeId'),user)
    kind=data.get('fragranceType')
    if kind not in TYPES:
        raise ValidationError({'fragranceType':'Select a configured fragrance type.'})
    if bottle.status!='active' or not 0<bottle.volumeMl<=10000:
        raise ValidationError({'bottleSizeId':'Choose an active bottle size.'})
    entries=fragrance.pricesByType.get(kind,{})
    if not isinstance(entries,dict) or not entries.get(bottle.pk):
        raise ValidationError({'fragranceType':'This fragrance has no price for the selected bottle and type.'})
    if solvent is not None:
        pass  # New product forms share the same organization solvent.
    elif data.get('solventId'):
        solvent=s.owned(m.Material,data['solventId'],user)
        if not active_ingredient(solvent) or material_type(solvent)!='Solvent':
            raise ValidationError({'solventId':'Choose an active solvent measured in ml.'})
    else:
        candidates=[x for x in m.Material.objects.filter(organization=user.organization,status='active',unit='ml').select_related('categoryRef','subcategoryRef').order_by('name','pk') if active_ingredient(x) and material_type(x)=='Solvent']
        solvent=next((x for x in candidates if 'alcohol' in x.name.lower()),candidates[0] if candidates else None)
        if not solvent:
            raise ValidationError({'solventId':'Configure an active solvent before creating products.'})
    concentration=TYPES[kind][1]
    return {**data,'recipe':[
        {'fragranceId':fragrance.pk,'materialId':oil.pk,'percentage':str(concentration)},
        {'materialId':solvent.pk,'percentage':str(100-concentration)},
    ]}

def formulation_preview(user, rows, bottle):
    """A read-only summary of the same ingredients and packaging used on save."""
    ingredients=[]
    for row in rows:
        material=s.owned(m.Material,row['materialId'],user)
        percentage=Decimal(row['percentage'])
        ingredients.append({**row,'name':material.name,'type':material_type(material),'unit':'ml',
                            'quantity':(bottle.volumeMl*percentage/100).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)})
    packaging=[{**row,'name':s.owned(m.Material,row['materialId'],user).name,'unit':'pcs'} for row in packaging_for(user,bottle)]
    return dict(recipe=ingredients,packaging=packaging,fillVolumeMl=bottle.volumeMl,
                oilPercentage=sum((Decimal(r['percentage']) for r in ingredients if r['type']=='Perfume Oil'),Decimal(0)),
                totalPercentage=sum((Decimal(r['percentage']) for r in ingredients),Decimal(0)))

@transaction.atomic
def save_product(user,data,instance=None):
    permit(user,'inventory.product.edit') if instance else permit(user,'inventory.product.create')
    from apps.accounts.models import Organization
    Organization.objects.select_for_update().get(pk=user.organization_id)
    if instance:
        instance=m.Product.objects.select_for_update().get(pk=instance.pk)
        if not instance.directBlend:raise ValidationError('Legacy products are preserved; create a new recipe product.')
        if data.get('recipeRevision')!=instance.recipeRevision:raise ValidationError('Product changed. Reload before saving.')
    data=resolve_product_form(user,data)
    formula_no=formula_number(data.get('formulaNo',instance.formulaNo if instance else ''));price=s.D(data.get('sellingPrice',0));volume=s.D(data.get('fillVolumeMl',instance.fillVolumeMl if instance else 1),True);minimum=Decimal(0)
    if volume>10000:raise ValidationError('Bottle volume must be up to 10000 ml.')
    rows=recipe(user,data.get('recipe'))
    # A direct product's primary fragrance must come from its validated recipe.
    fragrance_id=next((row['fragranceId'] for row in rows if row.get('fragranceId')),None)
    if data.get('fragranceId') and data['fragranceId']!=fragrance_id:
        raise ValidationError({'fragranceId':'Primary fragrance must match the first fragrance in the formulation.'})
    fragrance=s.owned(m.Fragrance,fragrance_id,user) if fragrance_id else None
    bottle_id=data.get('bottleSizeId',instance.bottleSizeRef_id if instance else None)
    bottle=None;packaging=[]
    if bottle_id:
        bottle=s.owned(m.BottleSize,bottle_id,user)
        if bottle.status!='active':raise ValidationError('Choose an active bottle size.')
        volume=bottle.volumeMl
        if volume<=0 or volume>10000:raise ValidationError('Bottle volume must be between 0 and 10000 ml.')
        packaging=instance.packagingRecipe if instance and instance.bottleSizeRef_id==bottle.pk and instance.packagingRecipe and not data.get('refreshPackaging') else packaging_for(user,bottle)
    elif not instance:
        raise ValidationError('Select a bottle with bottle, cap and pump configured in Bottle Setup.')
    elif instance.packagingRecipe:
        raise ValidationError('Select a bottle size for this packaged product.')
    fragrance_type=data.get('fragranceType',instance.fragranceType if instance else '')
    calculated=None
    if fragrance_type:
        from .pricing import calculate
        calculated=calculate(user,{**data,'fragranceType':fragrance_type,'recipe':rows,'bottleSizeId':bottle.pk if bottle else None,'pricingMode':data.get('pricingMode','auto')},lock=True)
        if data.get('pricingToken') and data['pricingToken']!=calculated['token']:raise ValidationError('Pricing changed. Refresh price and review the result before saving.')
        price=calculated['price']
    elif not instance:raise ValidationError('Select a fragrance type for the product.')
    if bottle and fragrance_type and fragrance:
        name=available_product_name(user,suggested_name(user,rows,bottle,fragrance_type),instance)
    elif instance and not fragrance_type:
        # Preserve the name of pre-existing untyped legacy products.
        name=instance.name
    else:
        raise ValidationError('Select a fragrance profile, bottle size and fragrance type.')
    material_ids=[r['materialId'] for r in rows]+[r['materialId'] for r in packaging]
    costs={x.pk:x.currentCost for x in m.Material.objects.select_for_update().filter(organization=user.organization,pk__in=material_ids).order_by('pk')}
    raw_cost=sum((volume*Decimal(r['percentage'])/100).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)*costs[r['materialId']] for r in rows)
    package_cost=sum(Decimal(r['quantity'])*costs[r['materialId']] for r in packaging)
    minimum=(raw_cost+package_cost).quantize(Decimal('.01'),rounding=ROUND_CEILING)
    if price<=0 or minimum>price:raise ValidationError('Selling price must be positive and cover the automatically calculated ingredient and packaging cost.')
    status=data.get('status','active')
    if status not in {'active','inactive'}:raise ValidationError('Invalid status.')
    values=dict(formulaNo=formula_no,fragranceFirst=bool(fragrance and bottle and fragrance_type),fragranceType=fragrance_type,pricingMode=data.get('pricingMode','auto') if fragrance_type else 'manual',pricingSnapshot=calculated['snapshot'] if calculated else {},bottleSizeRef=bottle,packagingRecipe=packaging,fragranceId=fragrance,name=name,directBlend=True,fillVolumeMl=volume,sellingPrice=price,minSellingPrice=minimum,recipe=rows,status=status,description=str(data.get('description',''))[:5000],category='Perfume')
    if instance:
        for k,v in values.items():setattr(instance,k,v)
        instance.recipeRevision+=1;instance.save();return instance
    return m.Product.objects.create(organization=user.organization,code='',**values)

def usage(product,qty):
    amount=product.fillVolumeMl*qty
    return [(row['materialId'],(amount*Decimal(row['percentage'])/100).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP),row['percentage']) for row in product.recipe]

def packaging_for(user,bottle):
    rows=[];seen=set()
    for role,field in [('Bottle','bottleMaterialRef'),('Cap','capMaterialRef'),('Pump / atomizer','pumpMaterialRef'),('Label','labelMaterialRef'),('Dip tube','dipTubeMaterialRef')]:
        key=getattr(bottle,field+'_id')
        if not key:
            if role=='Dip tube':continue
            raise ValidationError(f'Configure {role} for {bottle.name} in Bottle Setup.')
        material=s.owned(m.Material,key,user)
        if material.status!='active' or material.unit!='pcs' or material_type(material)!='Packaging':raise ValidationError(f'{role}: choose active Packaging stock measured in pcs.')
        expected={'Pump / atomizer':'Pump','Dip tube':'Dip Tube'}.get(role,role)
        if packaging_type(material)!=expected:raise ValidationError(f'{role}: select a matching packaging subtype in Bottle Setup.')
        if key in seen:raise ValidationError('Bottle, cap, pump and separate dip tube must be distinct stock materials.')
        seen.add(key);rows.append(dict(materialId=key,quantity='1',role=role))
    return rows

def requirements(product,qty):
    rows=[dict(materialId=k,quantity=q,unit='ml',percentage=p,kind='ingredient') for k,q,p in usage(product,qty)]
    for row in product.packagingRecipe:
        rows.append(dict(materialId=row['materialId'],quantity=Decimal(row['quantity'])*qty,unit='pcs',role=row['role'],kind='packaging'))
    return rows

def perfume_stock_location(user, loc=None):
    """Resolve direct perfume sales only; leave other inventory workflows unchanged."""
    if user.organization.singleLocationMode:
        return s.stock_location(user, loc)
    if loc is None:
        return None
    if loc.organization_id != user.organization_id or loc.status != 'active' or loc.isVirtual:
        raise ValidationError('Select an active physical stock location.')
    s.enforce_location(user, loc)
    if loc.kind == 'Branch' and loc.warehouse_id:
        loc = loc.warehouse
        if loc.organization_id != user.organization_id or loc.kind != 'Warehouse' or loc.status != 'active' or loc.isVirtual:
            raise ValidationError('The linked warehouse is not an active physical warehouse.')
        s.enforce_location(user, loc)
    return loc

def prepare_lines(user,branch,cart,lock=True):
    branch=perfume_stock_location(user,branch)
    products={};need=defaultdict(lambda:Decimal(0));seen=set()
    for row in cart:
        if not row.get('productId'):continue
        product=s.owned(m.Product,row['productId'],user);product=(m.Product.objects.select_for_update() if lock else m.Product.objects).get(pk=product.pk)
        if product.pk in seen:raise ValidationError('Duplicate product cart lines are not allowed.')
        seen.add(product.pk)
        if not product.directBlend or product.status!='active':raise ValidationError('Select an active recipe product.')
        if row.get('recipeRevision')!=product.recipeRevision:raise ValidationError(f'{product.name} changed. Refresh the product and review its recipe/price before checkout.')
        if not product.bottleSizeRef_id or len(product.packagingRecipe)<3:raise ValidationError(f'{product.name}: select a configured bottle in product editing before selling. Bottle, cap and pump stock are required.')
        from .pricing import for_product
        product._pricing=for_product(user,product,lock=lock)
        if product.fragranceType and row.get('pricingToken')!=product._pricing['token']:raise ValidationError(f'{product.name}: pricing changed. Refresh the product and review the price before checkout.')
        recipe(user,product.recipe);qty=s.integer(row.get('qty'));products[product.pk]=product
        for required in requirements(product,qty):
            key=required['materialId'];quantity=required['quantity']
            material=s.owned(m.Material,key,user)
            if required['kind']=='packaging' and packaging_type(material)!={'Pump / atomizer':'Pump','Dip tube':'Dip Tube'}.get(required['role'],required['role']):raise ValidationError(f'{material.name}: packaging subtype no longer matches its saved role.')
            if material.unit!=required['unit'] or material.status!='active' or (required['kind']=='packaging' and material_type(material)!='Packaging'):raise ValidationError(f'{material.name}: stock material is inactive or has changed type/unit.')
            if quantity<=0:raise ValidationError('Ingredient quantity is below stock precision; increase volume or percentage.')
            need[key]+=quantity
    errors=[]
    for key,quantity in sorted(need.items()):
        material=s.owned(m.Material,key,user);available=s.stock_for(user,branch,material).quantity if lock else (m.Stock.objects.filter(organization=user.organization,location=branch,material=material).values_list('quantity',flat=True).first() or Decimal(0))
        if available<quantity:errors.append(dict(materialId=key,name=material.name,required=str(quantity),available=str(available),unit=material.unit))
    if errors:raise ValidationError({'detail':'Insufficient stock: '+ '; '.join(f"{r['name']} required: {r['required']}{r['unit']}, available: {r['available']}{r['unit']}" for r in errors),'materials':errors})
    return products

def post_line(user,branch,invoice,row,products):
    branch=perfume_stock_location(user,branch)
    product=products[row['productId']];qty=s.integer(row.get('qty'));discount=s.D(row.get('discount',0));rate=product._pricing['price'];total=rate*qty-discount
    if total<0 or total/qty<product.minSellingPrice:raise ValidationError('Discount breaches minimum selling price.')
    snapshot=[];packaging_snapshot=[];cost=Decimal(0)
    for key,amount,percentage in usage(product,qty):
        material=s.owned(m.Material,key,user);cost+=amount*material.currentCost
        snapshot.append(dict(materialId=key,name=material.name,percentage=percentage,quantity=str(amount),unit='ml',fillVolumeMl=str(product.fillVolumeMl),revision=product.recipeRevision))
        s.post_stock(user,branch,material,-amount,'POS_BLEND',invoice.invoiceNumber,f'Blend {product.code}: {qty} x {product.fillVolumeMl} ml')
    for required in requirements(product,qty):
        if required['kind']!='packaging':continue
        material=s.owned(m.Material,required['materialId'],user);amount=required['quantity'];cost+=amount*material.currentCost
        packaging_snapshot.append(dict(materialId=material.pk,name=material.name,role=required['role'],quantity=str(amount),unit='pcs'))
        s.post_stock(user,branch,material,-amount,'POS_PACKAGING',invoice.invoiceNumber,f'Packaging {product.code}: {qty} bottles')
    return m.InvoiceLine.objects.create(organization=user.organization,invoice=invoice,product=product,productName=product.name,sku=product.code,qty=qty,rate=rate,discount=discount,total=total,costSnapshot=s.cash(cost/qty),recipeSnapshot=snapshot,packagingSnapshot=packaging_snapshot,pricingSnapshot=product._pricing['snapshot'])

def pos_stock_balances(user, location):
    state=s.POS_READ_CACHE.get()
    key=location.pk if location is not None else None
    if state is not None and state[0] is user and key in state[2]: return state[2][key]
    stocks=s.scoped_stocks(user).filter(variant__isnull=True,location__status='active',location__isVirtual=False,material__status='active')
    if location is not None: stocks=stocks.filter(location=location)
    balances=defaultdict(lambda: defaultdict(Decimal))
    for loc,material,qty in stocks.values_list('location_id','material_id','quantity'):
        balances[loc][material]+=qty
    if state is not None and state[0] is user: state[2][key]=balances
    return balances

def producible_stock(product,user,location=None):
    """Sum independent location capacities; never pool ingredients across sites."""
    if product.status!='active' or not product.bottleSizeRef_id or len(product.packagingRecipe)<3 or not product.recipe:
        return 0
    required=defaultdict(Decimal)
    for row in requirements(product,Decimal(1)):
        if row['quantity']<=0:return 0
        required[row['materialId']]+=row['quantity']
    if not required:return 0
    if location is not None or user.organization.singleLocationMode:
        location=perfume_stock_location(user,location)
    balances=pos_stock_balances(user,location)
    return sum(max(0,min(int(amounts[key]//qty) for key,qty in required.items())) for amounts in balances.values())

def product_data(product,user,branch=None):
    if branch is not None or user.organization.singleLocationMode:branch=perfume_stock_location(user,branch)
    rows=[];available=None
    for row in product.recipe:
        material=s.owned(m.Material,row['materialId'],user)
        balance=pos_stock_balances(user,branch).get(branch.pk,{}).get(material.pk,Decimal(0)) if branch else None
        per=(product.fillVolumeMl*Decimal(row['percentage'])/100).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)
        if branch and per>0:available=min(available,int(balance//per)) if available is not None else int(balance//per)
        rows.append(dict(**row,name=material.name,type=material_type(material),unit='ml',available=balance))
    packaging=[]
    for r in product.packagingRecipe:
        material=s.owned(m.Material,r['materialId'],user);balance=pos_stock_balances(user,branch).get(branch.pk,{}).get(material.pk,Decimal(0)) if branch else None
        if branch:available=min(available,int(balance//Decimal(r['quantity']))) if available is not None else int(balance//Decimal(r['quantity']))
        packaging.append(dict(**r,name=material.name,unit='pcs',available=balance))
    available=producible_stock(product,user,branch)
    from .pricing import for_product
    pricing_error=''
    try:pricing=for_product(user,product)
    except ValidationError as error:
        pricing_error=str(error.detail);available=0;pricing=dict(price=product.sellingPrice,snapshot=product.pricingSnapshot,token='')
    return s.json_num(dict(pricingError=pricing_error,fragranceType=product.fragranceType,pricingMode=product.pricingMode,pricing=pricing['snapshot'],pricingToken=pricing['token'],bottleSizeId=product.bottleSizeRef_id,packaging=packaging,id=product.pk,name=product.name,code=product.code,formulaNo=product.formulaNo,fragranceId=product.fragranceId_id,fragranceName=product.fragranceId.name if product.fragranceId_id else '',fillVolumeMl=product.fillVolumeMl,sellingPrice=pricing['price'],minSellingPrice=product.minSellingPrice,description=product.description,status=product.status,recipeRevision=product.recipeRevision,recipe=rows,available=available or 0))
