// 把等待用户允许的操作整理成容易看懂的内容。

const FILE_OPERATIONS = { write: '写入文件', append: '追加内容', edit: '修改文件', apply_patch: '应用补丁' }
const text = value => typeof value === 'string' ? value : JSON.stringify(value, null, 2)

function fileRows(value) {
  const operation = value.operation || ''
  const params = value[operation] || {}
  const { path, content, patch, old_string: before, new_string: after, ...rest } = params
  return [
    ['操作', FILE_OPERATIONS[operation] || operation], ['文件', path], ['内容', content ?? patch], ['原来的内容', before], ['改为', after],
    ['其他参数', Object.keys(rest).length ? rest : null],
  ]
}

function deployRows(value) {
  return [
    ['方式', value.kind === 'command' ? '启动一个后台服务' : '托管网页'], ['标题', value.title], ['目录', value.source_dir],
    ['启动命令', value.command], ['入口文件', value.entry], ['文件', value.files && Object.keys(value.files).join('\n')],
    ['环境变量', value.env && Object.keys(value.env).length ? value.env : null],
  ]
}

// 机械臂位姿的位置单位是 mm，角度单位是度。
function poseRows(label, pose, prefix = '') {
  if (!Array.isArray(pose) || pose.length !== 6) return [[label, pose]]
  const line = (names, values) => names.map((name, index) => `${prefix}${name} ${values[index]}`).join('  ')
  return [[`${label}（mm）`, line(['X', 'Y', 'Z'], pose.slice(0, 3))], [`${label}（度）`, line(['RX', 'RY', 'RZ'], pose.slice(3))]]
}

function seamRows(value) {
  return [['轨迹文件', value.trajectory_path], ['焊缝', value.seam_id], ['焊枪编号', value.tool_id], ['速度', `${value.vel ?? 5}%`]]
}

const builders = {
  file: fileRows, deploy: deployRows, bash: value => [['命令', value.command]],
  robot_move_to: value => poseRows('目标位姿', value.target_pose),
  robot_move_by: value => poseRows('移动量', value.delta_pose, 'Δ'),
  robot_move_seam: seamRows,
}

/** 返回 { label, value } 列表。没有登记的工具显示完整参数。 */
export function approvalRows(item) {
  const value = item.arguments || {}
  const build = builders[item.tool_name] || (() => [['参数', value]])
  const rows = build(value).filter(([, content]) => content !== undefined && content !== null && content !== '')
  return (rows.length ? rows : [['参数', value]]).map(([label, content]) => ({ label, value: text(content) }))
}

/** “本会话都允许”的范围，不能记住时返回 null。范围由 agent_flow 决定，这里只负责说明。 */
export function rememberScope(item) {
  const permissions = item?.permissions || []
  if (!permissions.length) return null
  const commands = permissions.filter(entry => entry.kind === 'command').map(entry => entry.value)
  const label = commands.length === permissions.length ? `执行 ${commands.join('、')} 命令` : permissions.map(entry => entry.label).join('、')
  const tip = '对会话里的所有智能体有效，可以在顶部的“权限”里撤销。'
  return { label, tip: commands.length ? `${tip}命令没有沙箱，之后的 ${commands.join('、')} 不再拦截，包括工作目录以外的文件。` : tip }
}
