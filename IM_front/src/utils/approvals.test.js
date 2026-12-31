import test from 'node:test'
import assert from 'node:assert/strict'
import { approvalRows, rememberScope } from './approvals.js'

test('命令直接显示原文', () => {
  assert.deepEqual(approvalRows({ tool_name: 'bash', arguments: { command: 'rm -rf dist' } }), [{ label: '命令', value: 'rm -rf dist' }])
})

test('文件操作显示操作、路径和内容', () => {
  const rows = approvalRows({ tool_name: 'file', arguments: { operation: 'write', write: { path: '/tmp/a.txt', content: 'hi' } } })
  assert.deepEqual(rows, [{ label: '操作', value: '写入文件' }, { label: '文件', value: '/tmp/a.txt' }, { label: '内容', value: 'hi' }])
})

test('文件操作不丢掉没有登记的参数', () => {
  const rows = approvalRows({ tool_name: 'file', arguments: { operation: 'edit', edit: { path: '/a', replace_all: true } } })
  assert.match(rows.at(-1).value, /replace_all/)
})

test('部署显示启动命令和环境变量', () => {
  const rows = approvalRows({ tool_name: 'deploy', arguments: { kind: 'command', title: '接口', command: 'node a.js', env: { A: '1' } } })
  assert.deepEqual(rows.map(row => row.label), ['方式', '标题', '启动命令', '环境变量'])
})

test('机械臂运动写明坐标、单位和速度', () => {
  assert.deepEqual(approvalRows({ tool_name: 'robot_move_to', arguments: { target_pose: [1, 2, 3, 0, 90, 0] } }),
    [{ label: '目标位姿（mm）', value: 'X 1  Y 2  Z 3' }, { label: '目标位姿（度）', value: 'RX 0  RY 90  RZ 0' }])
  assert.equal(approvalRows({ tool_name: 'robot_move_by', arguments: { delta_pose: [0, 0, -5, 0, 0, 0] } })[0].value, 'ΔX 0  ΔY 0  ΔZ -5')
  const seam = approvalRows({ tool_name: 'robot_move_seam', arguments: { trajectory_path: 'a.json', seam_id: 'L1', tool_id: 3, dry_run: false } })
  assert.deepEqual(seam.map(row => row.value), ['a.json', 'L1', '3', '5%'])
  assert.equal(approvalRows({ tool_name: 'robot_move_to', arguments: { target_pose: [1] } })[0].label, '目标位姿')
})

test('其他工具显示完整参数', () => {
  assert.deepEqual(approvalRows({ tool_name: 'x', arguments: { a: 1 } }), [{ label: '参数', value: '{\n  "a": 1\n}' }])
})

test('记住的范围写明命令名称，并说明没有沙箱', () => {
  const scope = rememberScope({ permissions: [{ kind: 'command', value: 'rm', label: '执行 rm 命令' }, { kind: 'command', value: 'sudo', label: '执行 sudo 命令' }] })
  assert.equal(scope.label, '执行 rm、sudo 命令')
  assert.match(scope.tip, /没有沙箱/)
})

test('目录和部署使用服务端给出的说明，没有范围时不能记住', () => {
  const scope = rememberScope({ permissions: [{ kind: 'directory', value: '/a', label: '修改 /a 里的文件' }] })
  assert.equal(scope.label, '修改 /a 里的文件')
  assert.doesNotMatch(scope.tip, /沙箱/)
  assert.equal(rememberScope({ permissions: [] }), null)
  assert.equal(rememberScope(null), null)
})
