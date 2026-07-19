import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AgentToolDefinition } from '@/api/agent'
import { buildToolDebugArguments, createToolDebugValues, getToolDebugSchema, MappedSchemaTree, ProductSourceManager, sortMappedSchemaEntries, ToolDefinitionToolbar } from './ProductSourceManager'

describe('ProductSourceManager security surface', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders dynamic source management without fixed tool-count copy', () => {
    const markup = renderToStaticMarkup(<ProductSourceManager/>)
    expect(markup).toContain('数据源')
    expect(markup).toContain('导入 OpenAPI')
    expect(markup).toContain('新增数据源')
    expect(markup).toContain('aria-label="搜索数据源"')
    expect(markup).toContain('aria-label="收起数据源列表"')
    expect(markup).not.toContain('<h2 class="text-sm font-semibold text-slate-900 dark:text-white">数据源</h2>')
    expect(markup).not.toContain('每个数据源可选择不同数量的工具。')
    expect(markup).not.toContain('技术映射')
    expect(markup).not.toContain('固定的三个')
    expect(markup).not.toContain('三个商品工具')
    expect(markup).not.toContain('选择后在右侧查看详情。')
    expect(markup).not.toContain('点击某一行进入字段、映射和工具级调试。')
    expect(markup).not.toContain('测试方案与接口配置')
    expect(markup).not.toContain('最近数据源探针结果')
    expect(markup).not.toContain('验证当前数据源')
    expect(markup).not.toContain('value="comment"')
    expect(markup).not.toContain('任意 Header')
    expect(markup).not.toContain('安全格式化')
    expect(markup).not.toContain('安全输出 Schema')
  })

  it('removes the source column and keeps the expand control in the detail panel when collapsed', () => {
    vi.stubGlobal('window', {
      localStorage: {
        getItem: () => '1',
        setItem: vi.fn(),
      },
    })

    const markup = renderToStaticMarkup(<ProductSourceManager/>)

    expect(markup).not.toContain('data-testid="product-source-list-panel"')
    expect(markup).toContain('data-testid="product-source-detail-panel"')
    expect(markup).toContain('aria-label="展开数据源列表"')
  })

  it('validates required debug fields and coerces values from the field form', () => {
    const schema = {
      type: 'object',
      properties: {
        product_id: { type: 'string', description: '商品 ID' },
        limit: { type: 'integer', default: 3 },
        only_in_stock: { type: 'boolean', default: true },
      },
      required: ['product_id'],
    }
    const values = createToolDebugValues(schema)
    expect(values).toEqual({ product_id: '', limit: '3', only_in_stock: 'true' })
    expect(buildToolDebugArguments(schema, values)).toEqual({
      argumentsJson: { limit: 3, only_in_stock: true },
      errors: { product_id: '此字段为必填项' },
    })
    expect(buildToolDebugArguments(schema, { ...values, product_id: 'SKU-1' })).toEqual({
      argumentsJson: { product_id: 'SKU-1', limit: 3, only_in_stock: true },
      errors: {},
    })
  })

  it('uses restricted OpenAPI mapping names for debug arguments', () => {
    const tool = {
      tool_kind: 'openapi_http_get_v1',
      input_schema_json: {
        type: 'object',
        properties: { q: { type: 'string' }, limit: { type: 'integer' } },
        required: ['q'],
      },
      field_mapping_json: {
        input: {
          q: { internal_name: 'query', mapped: true, mappable: true },
          limit: { internal_name: 'page_size', mapped: false, mappable: true },
        },
      },
    } as unknown as AgentToolDefinition

    expect(getToolDebugSchema(tool)).toEqual({
      type: 'object',
      properties: { query: { type: 'string' } },
      required: ['query'],
    })
  })

  it('prefers the backend runtime schema for imported stable product tools', () => {
    const tool = {
      tool_kind: 'product_http_get_v1',
      imported_from: 'openapi',
      input_schema_json: {
        type: 'object',
        properties: { q: { type: 'string' }, limit: { type: 'string', default: '50' } },
      },
      debug_input_schema_json: {
        type: 'object',
        properties: { query: { type: 'string' }, limit: { type: 'integer', default: 3, maximum: 3 } },
      },
      field_mapping_json: {
        input: {
          q: { internal_name: 'query', mapped: true, mappable: true },
          limit: { internal_name: 'limit', mapped: true, mappable: true },
        },
      },
    } as unknown as AgentToolDefinition

    expect(getToolDebugSchema(tool)).toEqual(tool.debug_input_schema_json)
    expect(buildToolDebugArguments(getToolDebugSchema(tool), createToolDebugValues(getToolDebugSchema(tool)))).toEqual({
      argumentsJson: { limit: 3 },
      errors: {},
    })
  })

  it('keeps an empty mapped stable schema empty in tool debug', () => {
    const tool = {
      tool_kind: 'product_http_get_v1',
      imported_from: 'openapi',
      input_schema_json: {
        type: 'object',
        properties: {
          query: { type: 'string' },
          max_depth: { type: 'integer', default: 3 },
          cursor: { type: 'string' },
        },
      },
      debug_input_schema_json: { type: 'object', properties: {} },
      field_mapping_json: { input: {} },
    } as unknown as AgentToolDefinition

    expect(getToolDebugSchema(tool)).toEqual({ type: 'object', properties: {} })
    expect(createToolDebugValues(getToolDebugSchema(tool))).toEqual({})
  })

  it('labels both mapping columns and points input/output flows in opposite directions', () => {
    const props = {
      schema: { type: 'object', properties: { q: { type: 'string' } } },
      mapping: { q: { internal_name: 'query', mapped: true, mappable: true } },
      onSchemaChange: vi.fn(),
      onMappingChange: vi.fn(),
    }
    const input = renderToStaticMarkup(<MappedSchemaTree {...props} direction="input" />)
    const output = renderToStaticMarkup(<MappedSchemaTree {...props} direction="output" />)

    for (const markup of [input, output]) {
      expect(markup).toContain('接口原始字段')
      expect(markup).toContain('平台工具字段')
    }
    expect(input).toMatch(/aria-label="输入数据流向"[^>]*>←<\/span>/)
    expect(output).toMatch(/aria-label="输出数据流向"[^>]*>→<\/span>/)
  })

  it('keeps save and cancel right-aligned in the same row as the tool tabs', () => {
    const markup = renderToStaticMarkup(<ToolDefinitionToolbar toolTab="output" saving={false} onTabChange={vi.fn()} onCancel={vi.fn()} onSave={vi.fn()}/>)

    expect(markup).toContain('aria-label="工具定义标签"')
    expect(markup).toContain('ml-auto flex shrink-0 items-center gap-2')
    expect(markup.indexOf('工具调试')).toBeLessThan(markup.indexOf('取消'))
    expect(markup.indexOf('取消')).toBeLessThan(markup.indexOf('保存工具定义'))
    expect(markup).not.toContain('<footer')
  })

  it('sorts enabled field mappings first and reorders immediately after a toggle', () => {
    const properties = {
      query: { type: 'string' },
      category_id: { type: 'string' },
      limit: { type: 'integer' },
    }
    const mapping = {
      query: { internal_name: 'query', mapped: false, mappable: true },
      category_id: { internal_name: 'category_id', mapped: true, mappable: true },
      limit: { internal_name: 'limit', mapped: false, mappable: true },
    }

    expect(sortMappedSchemaEntries(properties, mapping).map(([name]) => name)).toEqual([
      'category_id',
      'query',
      'limit',
    ])
    expect(sortMappedSchemaEntries(properties, {
      ...mapping,
      query: { ...mapping.query, mapped: true },
      category_id: { ...mapping.category_id, mapped: false },
    }).map(([name]) => name)).toEqual(['query', 'category_id', 'limit'])
  })

  it('promotes a schema branch when any nested output field is mapped', () => {
    const properties = {
      total: { type: 'integer' },
      items: {
        type: 'array',
        items: {
          type: 'object',
          properties: { id: { type: 'string' }, usercode: { type: 'string' } },
        },
      },
    }

    expect(sortMappedSchemaEntries(properties, {
      'items.usercode': { internal_name: 'model_or_sku', mapped: true, mappable: true },
    }).map(([name]) => name)).toEqual(['items', 'total'])
    expect(sortMappedSchemaEntries(properties, {
      'items.usercode': { internal_name: 'model_or_sku', mapped: false, mappable: true },
    }).map(([name]) => name)).toEqual(['total', 'items'])
  })
})
