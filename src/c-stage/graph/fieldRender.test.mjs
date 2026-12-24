import assert from 'node:assert/strict'
import test from 'node:test'
import {createElement} from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {createServer} from 'vite'

const server = await createServer({
  configFile:false, server:{middlewareMode:true,hmr:false,watch:null},
  optimizeDeps:{noDiscovery:true},
})
const {DependencyGraph} = await server.ssrLoadModule('/src/c-stage/graph/DependencyGraph.tsx')
const {ComparisonTable} = await server.ssrLoadModule('/src/c-stage/comparison/ComparisonTable.tsx')
const {AdvicePanel} = await server.ssrLoadModule('/src/ui/DecisionRooms.tsx')
await server.close()

const html = (component, props) => renderToStaticMarkup(createElement(component, props))

test('缺失前置不可当作无依赖，告警、节点、标题不泄漏内部 ID', () => {
  const out = html(DependencyGraph, {nodes:[
    {id:'private-id',title:'报告',dependsOn:['private-foreign']},
  ]})
  assert.match(out, /报告（缺 1 项）/)
  assert.match(out, /前置步骤缺失/)
  assert.doesNotMatch(out, /private-|>无</)
})

test('环节点及受阻下游均保留，只有涉环节点有独立告警', () => {
  const out = html(DependencyGraph, {nodes:[
    {id:'a',title:'制表',dependsOn:['b']},
    {id:'b',title:'审核',dependsOn:['a']},
    {id:'c',title:'交付',dependsOn:['a']},
  ]})
  assert.match(out, /循环与受阻步骤/)
  assert.match(out, /交付/)
  assert.equal(out.match(/aria-label="存在循环依赖"/g)?.length, 2)
})

test('评分并排展示，不把两个预测维度当作效果变化', () => {
  const rows = [{label:'甲',before:0,after:null,unit:'分'}, {label:'乙',before:1,after:8,unit:'分'}]
  const out = html(ComparisonTable, {rows, scores:true})
  assert.match(out, /近期.*长期/)
  assert.match(out, />0 分<.*>待核对<.*>1 分<.*>8 分</)
  assert.doesNotMatch(out, /变化|700\.0%|之前|之后/)
})

test('前后评测的百分比和零基线分别处理', () => {
  const out = html(ComparisonTable, {rows:[
    {label:'首轮',before:0,after:12,unit:'%'},
    {label:'次轮',before:50,after:60,unit:'%'},
  ]})
  assert.match(out, /12 个百分点.*基线为零/)
  assert.match(out, /10 个百分点.*20\.0%/)
})

test('AdvicePanel 将各方案近期和长期分数放入对应列并保留排除状态', () => {
  const out = html(AdvicePanel, {advice:{
    personal:null, consultation:{reason:'stable'},
    professional:{
      reason:'stable', recommendation:'甲', feasible:['甲'], weights:[100,9000], boundaries:[],
      assessments:[
        {name:'甲',short:2,long:9,reversible:true,evidence:['试验']},
        {name:'乙',short:7,long:3,reversible:false,evidence:['试验'],veto:'超预算'},
      ],
    },
  }})
  const rows = Array.from(out.matchAll(/<tr>(.*?)<\/tr>/gs), row =>
    Array.from(row[1].matchAll(/<t[hd]\b[^>]*>(.*?)<\/t[hd]>/gs), cell => cell[1].replace(/<[^>]*>/g, '')))
  assert.deepEqual(rows, [
    ['方案', '近期', '长期'],
    ['可行 · 甲', '2 分', '9 分'],
    ['已排除 · 乙', '7 分', '3 分'],
  ])
})

test('方案名称含已排除字样时也能区分同名的可行项和被否决项', () => {
  const out = html(AdvicePanel, {advice:{
    personal:null, consultation:{reason:'stable'},
    professional:{
      reason:'stable', recommendation:'甲（已排除）', feasible:['甲（已排除）'], weights:[100,9000], boundaries:[],
      assessments:[
        {name:'甲',short:4,long:8,eligible:false,reversible:false,evidence:['试验']},
        {name:'甲（已排除）',short:10,long:6,eligible:true,reversible:true,evidence:['试验']},
      ],
    },
  }})
  const labels = Array.from(out.matchAll(/<th scope="row"[^>]*>(.*?)<\/th>/gs), cell =>
    cell[1].replace(/<[^>]*>/g, ''))
  assert.deepEqual(labels, ['已排除 · 甲', '可行 · 甲（已排除）'])
})
