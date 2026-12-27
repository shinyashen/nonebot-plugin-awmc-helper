"""Stage 已移植纯求值 motion/node 行为的统一注册表。"""

from __future__ import annotations

from .stage_view import stage_camera_node
from .stage_motions_fx import (
    uv_set_motion,
    material_motion,
    collision_motion,
    uv_scroll_motion,
    essence_set_motion,
    texture_change_motion,
    texture_pattern_motion,
    material_interlocked_motion,
)
from .stage_nodes_mesh import (
    solid_node,
    primitive3d_node,
    multi_primitive_node,
)
from .stage_nodes_post import (
    dof_node,
    mlaa_node,
    bloom_node,
    fxaa3_node,
    bloom2_node,
    color2_node,
)
from .stage_nodes_star import star_particle_node, screen_particle_node
from .stage_motions_set import (
    motion_set_motion,
    camera_motion_set_motion,
    ordinal_motion_set_motion,
)
from .stage_nodes_basic import (
    fill_node,
    null_node,
    root_node,
    wind_node,
    primitive_node,
    time_rate_node,
)
from .stage_nodes_light import (
    fog_light_node,
    rim_light_node,
    light_mask_node,
    reflection_node,
    light_group_node,
    point_light_node,
    ambient_light_node,
    parallel_light_node,
    hemisphere_light_node,
)
from .stage_nodes_model import model_node, instanced_model_node
from .stage_motions_goal import goal_motion
from .stage_nodes_ribbon import ribbon_node, ribbon102_node
from .stage_nodes_shadow import shadow_node
from .stage_motions_param import send_param_motion
from .stage_motions_matrix import (
    matrix_motion,
    coordinate_motion,
    turn_camera_motion,
    multi_coordinate_motion,
)
from .stage_nodes_particle import particle_node
from .stage_motions_transform import (
    erase_motion,
    time_rate_motion,
    change_state_motion,
    fan_placement_motion,
    separate_erase_motion,
    table_placement_motion,
    linear_placement_motion,
)

STAGE_MOTIONS = {
    behavior.type: behavior
    for behavior in (
        matrix_motion,
        erase_motion,
        goal_motion,
        turn_camera_motion,
        linear_placement_motion,
        fan_placement_motion,
        table_placement_motion,
        coordinate_motion,
        material_motion,
        material_interlocked_motion,
        texture_pattern_motion,
        texture_change_motion,
        uv_set_motion,
        uv_scroll_motion,
        motion_set_motion,
        essence_set_motion,
        time_rate_motion,
        send_param_motion,
        change_state_motion,
        collision_motion,
        camera_motion_set_motion,
        ordinal_motion_set_motion,
        separate_erase_motion,
        multi_coordinate_motion,
    )
}

STAGE_NODES = {
    behavior.type: behavior
    for behavior in (
        root_node,
        null_node,
        primitive_node,
        fill_node,
        light_group_node,
        light_mask_node,
        time_rate_node,
        wind_node,
        ambient_light_node,
        parallel_light_node,
        point_light_node,
        fog_light_node,
        hemisphere_light_node,
        reflection_node,
        rim_light_node,
        model_node,
        instanced_model_node,
        primitive3d_node,
        multi_primitive_node,
        solid_node,
        particle_node,
        star_particle_node,
        screen_particle_node,
        ribbon102_node,
        ribbon_node,
        stage_camera_node,
        shadow_node,
        bloom_node,
        bloom2_node,
        color2_node,
        dof_node,
        fxaa3_node,
        mlaa_node,
    )
}


__all__ = ["STAGE_MOTIONS", "STAGE_NODES"]
